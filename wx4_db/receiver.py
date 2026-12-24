# -*- coding: utf-8 -*-
"""微信 4.x 本地数据库接收器（只读）。

作用：
  * 后台低频轮询 `db_storage/message/message_*.db`（仅当主库或 -wal 的
    size/mtime 变化时才重新复制快照并解密），发现白名单好友发来的新消息后
    放入队列，由机器人主循环推送给 noway；
  * 记录每次界面自动化发出的回复之后，在数据库里核对实际入库的发出内容，
    用于发现「只发出字面量 v」「根本没发出去」等异常；
  * 本模块绝不写入微信数据库，也不包含任何发消息能力。

取密钥 / 解密 / 路径探测改编自 Moect（GPL-3.0），本项目 AGPL-3.0。
"""
from __future__ import annotations

import atexit
import ctypes
import hashlib
import json
import os
import queue
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict, defaultdict, deque

from . import decrypt, key, paths

try:
    import zstandard as _zstd
except Exception:  # pragma: no cover - 可选依赖，用于压缩消息正文
    _zstd = None


DB_SOURCE_CONFIG_FILE = "wechat_db_source.json"

DEFAULT_CONFIG = {
    "enabled": True,
    "poll_seconds": 0.2,
    "account_wxid": "",
    "db_storage": "",
    "targets": {},
    "startup_catchup_seconds": 180,
    "verify_outgoing": True,
    "verify_timeout_seconds": 5.0,
}

TYPE_NAMES = {
    1: "文本", 3: "图片", 34: "语音", 42: "名片", 43: "视频",
    47: "动画表情", 48: "位置", 49: "应用消息", 50: "音视频通话",
    62: "小视频", 10000: "系统消息", 10002: "系统消息",
    11000: "动画表情",
}
KNOWN_BASE_TYPES = set(TYPE_NAMES) | set(range(1, 100))
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
MESSAGE_DB_RE = re.compile(r"^message_\d+\.db$", re.IGNORECASE)
OUTGOING_BUFFER_TTL = 12.0


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def _as_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
    return default


def load_db_source_config(path: str | None = None) -> dict:
    """读取 wechat_db_source.json（独立于会被 GUI 覆盖的 wechat_config_dev.json）。"""
    cfg = dict(DEFAULT_CONFIG)
    cfg["targets"] = {}
    if path and os.path.isfile(path):
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("配置文件顶层必须是 JSON 对象")
        cfg.update(raw)
    targets = cfg.get("targets")
    cfg["targets"] = targets if isinstance(targets, dict) else {}
    return cfg


# ---------------------------------------------------------------------------
# 文本 / 消息类型解码
# ---------------------------------------------------------------------------
def _zstd_decompress(data: bytes) -> bytes | None:
    if _zstd is None:
        return None
    try:
        return _zstd.ZstdDecompressor().decompress(data, max_output_size=4 * 1024 * 1024)
    except Exception:
        try:
            with _zstd.ZstdDecompressor().stream_reader(data) as reader:
                out = reader.read(4 * 1024 * 1024 + 1)
            return out if len(out) <= 4 * 1024 * 1024 else None
        except Exception:
            return None


def to_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        b = bytes(value)
        if b[:4] == ZSTD_MAGIC:
            raw = _zstd_decompress(b)
            return raw.decode("utf-8", "ignore") if raw else ""
        txt = b.decode("utf-8", "ignore")
        # 「短容器头 + 明文 + \x01\x00 尾」的裸文本
        start = txt.find("<")
        if 0 < start <= 24 and len(txt) > start:
            txt = txt[start:]
        end = txt.find("\x01\x00")
        if end > 0:
            txt = txt[:end]
        return txt
    return str(value)


def decode_content(message_content, compress_content) -> str:
    """按微信 4.x 规则取正文：ZSTD 解压 / compress_content / 裸文本。"""
    for blob in (message_content, compress_content):
        if isinstance(blob, (bytes, bytearray)) and bytes(blob)[:4] == ZSTD_MAGIC:
            t = to_text(blob)
            if t:
                return t
    for blob in (compress_content, message_content):
        t = to_text(blob)
        if t and t.strip():
            return t.strip()
    return ""


def normalize_local_type(value) -> int:
    """4.x 的 local_type 可能是 (subtype << 32) | base_type 的复合值。"""
    try:
        t = int(value)
    except (TypeError, ValueError):
        return 0
    if t <= 0xFFFF:
        return t
    base = t & 0xFFFFFFFF
    if base in KNOWN_BASE_TYPES:
        return base
    return base & 0xFF


def _xml_root(text: str):
    if not text:
        return None
    s = text.strip()
    i = s.find("<")
    if i < 0:
        return None
    s = s[i:]
    try:
        return ET.fromstring(s)
    except ET.ParseError:
        pass
    fixed = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", s)
    try:
        return ET.fromstring(fixed)
    except ET.ParseError:
        return None


def normalize_compare(text: str) -> str:
    """发出内容核对用归一化：仅去掉全部空白。"""
    return re.sub(r"\s+", "", str(text or ""))


def _preview(text: str, limit: int = 80) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s if len(s) <= limit else s[:limit] + "…"


def classify_message(raw_type, content: str):
    """把数据库消息映射为可转发的 (text, image_count)；系统/未知消息返回 None。"""
    mtype = normalize_local_type(raw_type)
    if mtype == 1:
        text = (content or "").strip()
        return (text, 0) if text else None
    if mtype == 3:
        return ("", 1)
    if mtype in (10000, 10002):
        return None
    if mtype == 49:
        root = _xml_root(content)
        title = ""
        sub_type = 0
        if root is not None:
            app = root if root.tag == "appmsg" else root.find(".//appmsg")
            if app is not None:
                title = (app.findtext("title") or "").strip()
                try:
                    sub_type = int((app.findtext("type") or "0").strip() or 0)
                except ValueError:
                    sub_type = 0
        if sub_type in (1, 57) and title:
            # 文本应用消息 / 引用回复：标题即对方实际输入的文字
            return (title, 0)
        label = title or "应用消息"
        return (f"[{label}]", 0)
    placeholders = {
        34: "[语音]",
        42: "[名片]",
        43: "[视频]",
        47: "[动画表情]",
        48: "[位置]",
        50: "[音视频通话]",
        62: "[视频]",
        11000: "[动画表情]",
    }
    if mtype in placeholders:
        return (placeholders[mtype], 0)
    return None


# ---------------------------------------------------------------------------
# 接收器
# ---------------------------------------------------------------------------
class WeChatDbReceiver:
    """后台只读轮询微信 4.x 数据库，输出新消息并核对发出回复。"""

    def __init__(self, config: dict, target_names=None, log_fn=None):
        self.config = dict(DEFAULT_CONFIG)
        self.config.update(config or {})
        self.log = log_fn or (lambda msg: None)
        self.enabled = _as_bool(self.config.get("enabled"), True)
        try:
            self.poll_seconds = max(0.08, min(5.0, float(self.config.get("poll_seconds", 0.2))))
        except (TypeError, ValueError):
            self.poll_seconds = 0.2
        try:
            self.catchup_seconds = max(0.0, min(3600.0, float(self.config.get("startup_catchup_seconds", 180))))
        except (TypeError, ValueError):
            self.catchup_seconds = 180.0
        self.verify_outgoing = _as_bool(self.config.get("verify_outgoing"), True)
        try:
            self.verify_timeout = max(0.5, min(30.0, float(self.config.get("verify_timeout_seconds", 5.0))))
        except (TypeError, ValueError):
            self.verify_timeout = 5.0

        self.account_wxid_cfg = str(self.config.get("account_wxid") or "").strip()
        self.db_storage_cfg = str(self.config.get("db_storage") or "").strip()
        self.explicit_targets = {
            str(k).strip(): str(v or "").strip()
            for k, v in (self.config.get("targets") or {}).items()
            if str(k).strip()
        }
        names = []
        for n in list(target_names or []) + list(self.explicit_targets.keys()):
            s = str(n).strip()
            if s and s not in names:
                names.append(s)
        self.target_names = names

        self._incoming = queue.Queue()
        self._retry = deque()  # 转发失败重排队：优先于新消息、保持原始顺序
        self._lock = threading.RLock()
        # 保护「重新解密快照文件 + 读取解密库」的临界区，避免后台轮询与发送前/后
        # 同步读库验收同时写同一个解密目标文件或交叉读半截文件。
        # 锁顺序固定为 _db_io_lock -> _lock，反向不得嵌套。
        self._db_io_lock = threading.RLock()
        self._stop = threading.Event()
        self._first_attempt_done = threading.Event()
        self._thread = None

        self._healthy = False
        self._healthy_since = 0.0
        self._initialized_once = False
        self._last_err_log = 0.0
        self._last_err_msg = ""

        self._account = None
        self._wxid = ""
        self._db_storage = ""
        self._workdir = None
        self._keys = {}
        self._total_salts = 0
        self._resolved_keys = 0

        self._targets = {}
        self._msg_rels = []
        self._dec_paths = {}
        self._last_msg_sig = None
        self._cursors = {}
        self._seen_servers = OrderedDict()

        self._pending_out = []
        self._outgoing_buffer = defaultdict(deque)
        self._verify_seq = 0
        atexit.register(self._cleanup_workdir)

    # -- 生命周期 ---------------------------------------------------------
    def start(self, wait_seconds: float = 0.0):
        if not self.enabled:
            return
        self._thread = threading.Thread(target=self._run, name="wx4-db-receiver", daemon=True)
        self._thread.start()
        if wait_seconds and wait_seconds > 0:
            self._first_attempt_done.wait(timeout=wait_seconds)

    def stop(self):
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        self._cleanup_workdir()

    @property
    def healthy(self) -> bool:
        with self._lock:
            return bool(self._healthy and self._initialized_once)

    def covers_target(self, display_name: str) -> bool:
        with self._lock:
            return bool(self._healthy and self._initialized_once and display_name in self._targets)

    def covered_target_names(self) -> list[str]:
        with self._lock:
            if not (self._healthy and self._initialized_once):
                return []
            return list(self._targets.keys())

    def status(self) -> dict:
        with self._lock:
            return {
                "enabled": self.enabled,
                "healthy": self.healthy,
                "wxid": self._wxid,
                "targets": dict(self._targets),
                "pending_outgoing_checks": len(self._pending_out),
            }

    # -- 主循环 -----------------------------------------------------------
    def _run(self):
        failures = 0
        while not self._stop.is_set():
            if not self._healthy:
                try:
                    # 每次（重）连都做补偿：覆盖掉线期间到达、界面 OCR 可能尚未来得及
                    # 转发的消息；已入队过的 server_id 记在 _seen_servers 中不会重复。
                    self.initialize(catchup=True)
                    failures = 0
                    self._last_err_msg = ""
                    self._first_attempt_done.set()
                except Exception as e:
                    failures += 1
                    self._first_attempt_done.set()
                    with self._lock:
                        self._healthy = False
                    self._log_error_throttled(str(e))
                    self._stop.wait(2.0 if failures <= 3 else 5.0)
                    continue
            try:
                self._poll_once()
                self._stop.wait(self.poll_seconds)
            except Exception as e:
                with self._lock:
                    self._healthy = False
                self._log_error_throttled(f"轮询中断，切回界面识别兜底: {e}")
                self._stop.wait(1.0)

    def _log_error_throttled(self, message: str):
        now = time.monotonic()
        if message != self._last_err_msg or now - self._last_err_log >= 60.0:
            self.log(f"⚠️ [读库接收] {message}")
            self._last_err_msg = message
            self._last_err_log = now

    # -- 初始化 -----------------------------------------------------------
    def _locate_account(self) -> dict:
        if self.db_storage_cfg:
            storage = os.path.abspath(self.db_storage_cfg)
            if not os.path.isdir(storage):
                raise RuntimeError(f"配置的 db_storage 不存在: {storage}")
            dir_name = os.path.basename(os.path.dirname(storage))
            wxid = self.account_wxid_cfg or paths.split_wxid(dir_name)
            return {"dir_name": dir_name, "wxid": wxid, "path": os.path.dirname(storage),
                    "db_storage": storage, "mtime": 0}
        acc = paths.find_account(self.account_wxid_cfg or None)
        if not acc:
            if self.account_wxid_cfg:
                raise RuntimeError(f"未找到账号数据目录: {self.account_wxid_cfg}")
            raise RuntimeError("未找到微信 4.x 数据目录 xwechat_files")
        return acc

    def _extract_keys(self):
        t0 = time.time()
        ex = key.KeyExtractor(self._db_storage)
        ex.extract()
        keys = {}
        for item in ex.db_files:
            salt = item.get("salt")
            key_hex = ex.keys.get(salt)
            if key_hex:
                rel = str(item.get("rel") or "").replace("\\", "/")
                keys[rel] = bytes.fromhex(key_hex)
        self._keys = keys
        self._total_salts = len(ex.salt_index)
        self._resolved_keys = len(keys)
        if not keys:
            raise RuntimeError("未能从微信进程提取到数据库密钥（请确认微信已登录且未被最小化到托盘）")
        self._log(f"🔑 [读库接收] 已提取 {len(keys)}/{self._total_salts} 个数据库密钥（{time.time() - t0:.2f}s）")

    def _log(self, message: str):
        try:
            self.log(message)
        except Exception:
            pass

    def _cleanup_workdir(self):
        wd = self._workdir
        self._workdir = None
        if wd:
            shutil.rmtree(wd, ignore_errors=True)
        self._dec_paths = {}

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            k32.OpenProcess.restype = ctypes.c_void_p
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle.restype = ctypes.c_int
            handle = k32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                k32.CloseHandle(handle)
                return True
            return ctypes.get_last_error() == 5  # ACCESS_DENIED -> 进程仍存在
        except Exception:
            return True  # 无法判断时保守跳过清理

    def _sweep_stale_workdirs(self):
        """清理以前被强杀进程遗留的解密临时目录（仅限本机已不存在的 PID）。"""
        base = tempfile.gettempdir()
        my_pid = os.getpid()
        try:
            names = os.listdir(base)
        except OSError:
            return
        for name in names:
            if not name.startswith("wx4rx_"):
                continue
            parts = name.split("_")
            try:
                pid = int(parts[1])
            except (IndexError, ValueError):
                continue
            if pid == my_pid or self._pid_alive(pid):
                continue
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)

    def initialize(self, catchup: bool = False):
        """定位账号、取密钥、解出联系人/消息库并建立游标基线。"""
        t0 = time.time()
        self._cleanup_workdir()
        self._sweep_stale_workdirs()
        self._healthy = False
        self._last_msg_sig = None
        with self._lock:
            self._targets = {}
            self._cursors = {}
            # _seen_servers 跨重连保留：重连补偿时据此跳过已经转发过的消息
            self._pending_out = []
            self._outgoing_buffer = defaultdict(deque)

        acc = self._locate_account()
        self._account = acc
        self._wxid = str(acc.get("wxid") or "").strip()
        self._db_storage = str(acc.get("db_storage") or "")
        if not self._wxid or not self._db_storage:
            raise RuntimeError("账号目录缺少 wxid 或 db_storage")
        self._extract_keys()

        self._workdir = tempfile.mkdtemp(prefix=f"wx4rx_{os.getpid()}_")
        self._resolve_targets()
        if not self._targets:
            raise RuntimeError("未能在通讯录中定位任何白名单好友（可在 wechat_db_source.json 的 targets 显式填写 昵称->wxid）")

        self._refresh_message_dbs(force=True)
        self._init_baseline(catchup=catchup)
        # 让下一次轮询强制刷新一次，接住初始化快照之后才落库的消息
        self._last_msg_sig = None

        with self._lock:
            self._healthy = True
            self._healthy_since = time.monotonic()
            self._initialized_once = True
        target_desc = "、".join(f"{n}->{w}" for n, w in self._targets.items())
        self._log(
            f"📚 [读库接收] 已接入微信数据库：账号 {self._wxid}，目标 {target_desc}"
            f"（消息库 {len(self._msg_rels)} 个，耗时 {time.time() - t0:.2f}s）"
        )
        if self._last_err_msg:
            self._log("✅ [读库接收] 已恢复正常")
            self._last_err_msg = ""

    def _decrypt_contact_rows(self) -> list[dict]:
        rel = "contact/contact.db"
        if rel not in self._keys:
            # 兼容偶尔使用反斜杠或不同层级的键
            candidates = [k for k in self._keys if k.lower().endswith("contact/contact.db")]
            if not candidates:
                raise RuntimeError("缺少 contact.db 密钥，无法解析好友 wxid")
            rel = candidates[0]
        out_path, _ = self._decrypt_rel(rel, retries=3)
        rows = []
        con = sqlite3.connect("file:" + out_path.replace("\\", "/") + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
            for table in ("contact", "stranger"):
                if table not in tables:
                    continue
                try:
                    cur = con.execute(f'SELECT * FROM "{table}"')
                except sqlite3.Error:
                    continue
                for r in cur:
                    d = dict(r)
                    username = d.get("username") or d.get("user_name") or ""
                    if isinstance(username, bytes):
                        username = username.decode("utf-8", "ignore")
                    if not username:
                        continue
                    fields = []
                    for f in ("remark", "nick_name", "alias", "username"):
                        v = d.get(f)
                        if isinstance(v, bytes):
                            v = v.decode("utf-8", "ignore")
                        if v:
                            fields.append(str(v))
                    rows.append({"username": str(username), "fields": fields})
        finally:
            con.close()
        return rows

    @staticmethod
    def _norm_name(value: str) -> str:
        return re.sub(r"\s+", "", str(value or "")).strip().lower()

    def _resolve_targets(self):
        rows = self._decrypt_contact_rows()
        by_name = {}
        for row in rows:
            u = row["username"]
            if u.endswith("@chatroom") or u.startswith("gh_"):
                continue
            for field in row["fields"]:
                n = self._norm_name(field)
                if n:
                    by_name.setdefault(n, [])
                    if u not in by_name[n]:
                        by_name[n].append(u)
        resolved = {}
        for display in self.target_names:
            explicit = self.explicit_targets.get(display, "")
            if explicit:
                if explicit.endswith("@chatroom"):
                    self._log(f"⚠️ [读库接收] 目标【{display}】配置的是群聊 {explicit}，已跳过")
                    continue
                resolved[display] = explicit
                continue
            cands = by_name.get(self._norm_name(display)) or []
            if len(cands) == 1:
                resolved[display] = cands[0]
            elif len(cands) > 1:
                self._log(
                    f"⚠️ [读库接收] 通讯录中有多个联系人匹配【{display}】({','.join(cands)})，"
                    "请在 wechat_db_source.json 的 targets 里显式指定 wxid，已跳过"
                )
            else:
                self._log(f"⚠️ [读库接收] 通讯录中未找到好友【{display}】，已跳过（可显式配置 targets）")
        with self._lock:
            self._targets = resolved

    # -- 解密与快照 -------------------------------------------------------
    def _src_path(self, rel: str) -> str:
        return os.path.join(self._db_storage, *rel.split("/"))

    def _decrypt_rel(self, rel: str, retries: int = 3) -> tuple[str, dict]:
        if rel not in self._keys:
            raise KeyError(rel)
        src = self._src_path(rel)
        snap_dir = os.path.join(self._workdir, "snap", rel.replace("/", "__"))
        out_path = os.path.join(self._workdir, "dec", *rel.split("/"))
        enc_key = self._keys[rel]
        last_err = None
        for attempt in range(retries):
            try:
                snap = decrypt.snapshot_db(src, snap_dir, retries=3)
                info = decrypt.decrypt_file(snap, out_path, enc_key)
                return out_path, info
            except decrypt.DecryptError as e:
                last_err = e
                break
            except (decrypt.SnapshotError, OSError) as e:
                last_err = e
                if attempt + 1 < retries:
                    time.sleep(0.04 * (attempt + 1))
        raise RuntimeError(f"解密 {rel} 失败: {last_err}")

    def _discover_message_rels(self) -> list[str]:
        rels = []
        for root, _dirs, files in os.walk(self._db_storage):
            for name in files:
                if MESSAGE_DB_RE.match(name):
                    full = os.path.join(root, name)
                    rels.append(os.path.relpath(full, self._db_storage).replace("\\", "/"))
        rels.sort()
        return rels

    def _message_sig(self, rels: list[str]):
        sig = []
        for rel in rels:
            src = self._src_path(rel)
            sig.append((rel, decrypt.file_sig(src), decrypt.file_sig(src + "-wal")))
        return tuple(sig)

    def _refresh_message_dbs(self, force: bool = False) -> bool:
        rels = self._discover_message_rels()
        if not rels:
            raise RuntimeError("未找到 message_*.db 消息库")
        sig_before = self._message_sig(rels)
        if not force and sig_before == self._last_msg_sig and self._dec_paths:
            return False

        missing = [r for r in rels if r not in self._keys]
        if missing:
            self._extract_keys()
            missing = [r for r in rels if r not in self._keys]
            if missing:
                raise RuntimeError(f"缺少消息库密钥: {', '.join(missing)}")

        new_paths = {}
        last_err = None
        for attempt in range(2):
            try:
                new_paths = {}
                for rel in rels:
                    out_path, _info = self._decrypt_rel(rel, retries=3)
                    new_paths[rel] = out_path
                last_err = None
                break
            except RuntimeError as e:
                last_err = e
                if "解密" in str(e) and "密钥校验失败" in str(e) and attempt == 0:
                    self._log("⚠️ [读库接收] 密钥校验失败，重新提取微信密钥后重试")
                    self._extract_keys()
                    if any(r not in self._keys for r in rels):
                        raise
                    continue
                raise
        if last_err:
            raise last_err

        self._dec_paths = new_paths
        self._msg_rels = rels
        # 记录「解密前」的文件签名：若解密期间微信又有新写入，下一次轮询
        # 会发现签名变化并立即再刷新，绝不漏掉快照之后才提交的消息。
        self._last_msg_sig = sig_before
        return True

    @staticmethod
    def _table_for(wxid: str) -> str:
        return "Msg_" + hashlib.md5(wxid.encode("utf-8")).hexdigest()

    @staticmethod
    def _read_name2id(con) -> dict:
        names = {}
        try:
            for rid, uname in con.execute("SELECT rowid, user_name FROM Name2Id"):
                if isinstance(uname, bytes):
                    uname = uname.decode("utf-8", "ignore")
                names[int(rid)] = str(uname or "")
        except sqlite3.Error:
            pass
        return names

    @staticmethod
    def _ro_connect(path: str) -> sqlite3.Connection:
        con = sqlite3.connect("file:" + path.replace("\\", "/") + "?mode=ro", uri=True, timeout=1.0)
        con.row_factory = sqlite3.Row
        return con

    # -- 启动基线 / 补偿 ---------------------------------------------------
    def _init_baseline(self, catchup: bool):
        cutoff = time.time() - self.catchup_seconds
        catchup_items = []
        skipped_dup = 0
        cursors = {}
        for rel in self._msg_rels:
            shard = os.path.basename(rel)
            con = self._ro_connect(self._dec_paths[rel])
            try:
                tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
                names = self._read_name2id(con)
                for display, wxid in self._targets.items():
                    table = self._table_for(wxid)
                    if table not in tables:
                        continue
                    row = con.execute(f'SELECT max(local_id) AS m FROM "{table}"').fetchone()
                    max_id = int(row["m"] or 0) if row else 0
                    cursors[(shard, display)] = max_id
                    if not (catchup and self.catchup_seconds > 0):
                        continue
                    recent = con.execute(
                        f'SELECT local_id, server_id, local_type, real_sender_id, create_time, '
                        f'message_content, compress_content FROM "{table}" '
                        f'ORDER BY local_id DESC LIMIT 80'
                    ).fetchall()
                    pending = []
                    for r in reversed(recent):
                        sender = names.get(int(r["real_sender_id"] or 0), "")
                        if sender == self._wxid:
                            pending = []
                        elif sender == wxid:
                            if int(r["create_time"] or 0) >= cutoff:
                                pending.append(r)
                    for r in pending:
                        item = self._row_to_incoming(display, r, shard)
                        if item is None:
                            continue
                        try:
                            sid = int(r["server_id"] or 0)
                        except (TypeError, ValueError):
                            sid = 0
                        if sid and not self._remember_server_id(sid):
                            skipped_dup += 1
                            continue
                        catchup_items.append((int(r["create_time"] or 0), shard, int(r["local_id"] or 0), item))
            finally:
                con.close()
        with self._lock:
            self._cursors = cursors
        if catchup_items:
            catchup_items.sort(key=lambda x: (x[0], x[1], x[2]))
            for _ct, _sh, _lid, item in catchup_items:
                self._incoming.put(item)
        if catchup_items or skipped_dup:
            extra = f"（跳过此前已转发的 {skipped_dup} 条）" if skipped_dup else ""
            self._log(f"📥 [读库接收] 启动/重连补偿发现 {len(catchup_items)} 条尚未回复的近期消息，已入队{extra}")

    # -- 轮询 -------------------------------------------------------------
    def _poll_once(self):
        self._expire_verifications()
        with self._lock:
            has_targets = bool(self._targets)
        if not has_targets:
            return

        # 一次轮询内跨分片按时间归并；每个分片只在有变化时打开一次
        new_rows = []
        cursor_updates = {}
        with self._db_io_lock:
            refreshed = self._refresh_message_dbs(force=False)
            if not refreshed:
                return
            dec_paths = dict(self._dec_paths)
            msg_rels = list(self._msg_rels)
            with self._lock:
                targets_snapshot = dict(self._targets)
            for rel in msg_rels:
                shard = os.path.basename(rel)
                if rel not in dec_paths:
                    continue
                con = self._ro_connect(dec_paths[rel])
                try:
                    tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
                    names = self._read_name2id(con)
                    for display, wxid in targets_snapshot.items():
                        table = self._table_for(wxid)
                        if table not in tables:
                            continue
                        with self._lock:
                            cursor = int(self._cursors.get((shard, display), 0))
                        rows = con.execute(
                            f'SELECT local_id, server_id, local_type, real_sender_id, create_time, '
                            f'message_content, compress_content FROM "{table}" '
                            f'WHERE local_id > ? ORDER BY local_id ASC',
                            (cursor,),
                        ).fetchall()
                        if not rows:
                            continue
                        max_lid = max(int(r["local_id"]) for r in rows)
                        cursor_updates[(shard, display)] = max_lid
                        for r in rows:
                            new_rows.append((int(r["create_time"] or 0), shard, int(r["local_id"] or 0),
                                             display, wxid, names, r))
                finally:
                    con.close()

        if cursor_updates:
            with self._lock:
                for k, v in cursor_updates.items():
                    self._cursors[k] = max(int(self._cursors.get(k, 0)), int(v))

        new_rows.sort(key=lambda x: (x[0], x[1], x[2]))
        for _ct, shard, local_id, display, wxid, names, row in new_rows:
            self._handle_new_row(display, wxid, shard, local_id, names, row)
        self._expire_verifications()

    def _decode_row_text(self, row) -> tuple[str, str]:
        """返回 (完整正文, 归一化文本)；非文本返回空串。"""
        raw_type = row["local_type"]
        mtype = normalize_local_type(raw_type)
        content = decode_content(row["message_content"], row["compress_content"])
        if mtype == 1:
            return content, normalize_compare(content)
        shown = classify_message(raw_type, content)
        if shown is not None:
            return shown[0], normalize_compare(shown[0])
        return "", ""

    def _row_to_incoming(self, display: str, row, shard: str):
        raw_type = row["local_type"]
        content = decode_content(row["message_content"], row["compress_content"])
        shown = classify_message(raw_type, content)
        if shown is None:
            return None
        text, image_count = shown
        return {
            "target": display,
            "kind": "image" if image_count else "text",
            "text": text,
            "image_count": int(image_count),
            "type": normalize_local_type(raw_type),
            "time": int(row["create_time"] or 0),
            "shard": shard,
            "local_id": int(row["local_id"] or 0),
        }

    def _remember_server_id(self, server_id: int) -> bool:
        """记录 server_id 用于跨分片去重；返回 True 表示首次出现。"""
        if not server_id:
            return True
        with self._lock:
            if server_id in self._seen_servers:
                return False
            self._seen_servers[server_id] = True
            while len(self._seen_servers) > 4000:
                self._seen_servers.popitem(last=False)
        return True

    def _handle_new_row(self, display, wxid, shard, local_id, names, row):
        sender = names.get(int(row["real_sender_id"] or 0), "")
        try:
            server_id = int(row["server_id"] or 0)
        except (TypeError, ValueError):
            server_id = 0

        if sender == self._wxid:
            if not self._remember_server_id(server_id):
                return
            full_text, norm = self._decode_row_text(row)
            with self._lock:
                buf = self._outgoing_buffer[display]
                buf.append({
                    "shard": shard,
                    "local_id": local_id,
                    "norm": norm,
                    "raw": full_text,
                    "ts": time.monotonic(),
                })
                self._trim_outgoing_buffer(buf)
                self._match_new_outgoing_locked(display, buf[-1])
            return

        if sender != wxid:
            # 1:1 会话里除自己和好友外的未知发送者：忽略，避免误转系统/自己消息
            return
        if not self._remember_server_id(server_id):
            return

        item = self._row_to_incoming(display, row, shard)
        if item is None:
            if normalize_local_type(row["local_type"]) not in (10000, 10002):
                self._log(
                    f"ℹ️ [读库接收] 跳过暂不转发的消息类型 {normalize_local_type(row['local_type'])}"
                    f"（{display}）"
                )
            return
        self._incoming.put(item)
        if item["image_count"]:
            self._log(f"📥 [读库接收] 收到【{display}】{item['image_count']} 张图片/表情")
        else:
            self._log(f"📥 [读库接收] 收到【{display}】: {_preview(item['text'])}")

    # -- 主循环取消息 -----------------------------------------------------
    def get_incoming_nowait(self):
        if self._retry:
            return self._retry.popleft()
        try:
            return self._incoming.get_nowait()
        except queue.Empty:
            return None

    def requeue_incoming(self, item):
        """转发 noway 失败时重试：插入队首（按调用顺序），优先于新到消息且不打乱顺序。"""
        if item:
            self._retry.append(item)

    # -- 发出回复核对 -----------------------------------------------------
    def capture_cursor(self, display: str) -> dict:
        """发送前调用：记录当前各分片已读游标，之后据此判断哪些是新增发出消息。"""
        with self._lock:
            return {shard: cur for (shard, tgt), cur in self._cursors.items() if tgt == display}

    @staticmethod
    def _entry_after_since(entry: dict, since: dict, created_ts: float) -> bool:
        shard = entry["shard"]
        if shard in since:
            return entry["local_id"] > int(since.get(shard, -1))
        return entry["ts"] >= created_ts - 0.2

    @staticmethod
    def _trim_outgoing_buffer(buf: deque):
        cutoff = time.monotonic() - OUTGOING_BUFFER_TTL
        while buf and buf[0]["ts"] < cutoff:
            buf.popleft()
        while len(buf) > 50:
            buf.popleft()

    def _match_new_outgoing_locked(self, display: str, entry: dict):
        """新发出的数据库行到达时，尝试匹配等待中的一条核对记录。"""
        buf = self._outgoing_buffer.get(display)
        for idx, rec in enumerate(self._pending_out):
            if rec["target"] != display:
                continue
            if not self._entry_after_since(entry, rec["since"], rec["created_ts"]):
                continue
            if rec["expected_norm"] and entry["norm"] == rec["expected_norm"]:
                del self._pending_out[idx]
                if buf is not None:
                    try:
                        buf.remove(entry)
                    except ValueError:
                        pass
                self._log(
                    f"✅ [读库核对] 已确认回复写入数据库【{display}】: {_preview(rec['expected'])}"
                )
                return

    def expect_outgoing(self, display: str, text: str, since_cursor: dict | None):
        """发送成功后调用：登记一条发出内容核对（异步，不阻塞发送）。"""
        if not self.verify_outgoing or not text or since_cursor is None:
            return
        expected_norm = normalize_compare(text)
        if not expected_norm:
            return
        now = time.monotonic()
        rec = {
            "target": display,
            "expected": str(text),
            "expected_norm": expected_norm,
            "since": dict(since_cursor),
            "created_ts": now,
            "deadline": now + self.verify_timeout,
        }
        with self._lock:
            if not self._healthy:
                return
            buf = self._outgoing_buffer.get(display)
            if buf:
                for idx, entry in enumerate(buf):
                    if not self._entry_after_since(entry, rec["since"], rec["created_ts"]):
                        continue
                    if entry["norm"] == expected_norm:
                        del buf[idx]
                        self._log(
                            f"✅ [读库核对] 已确认回复写入数据库【{display}】: {_preview(text)}"
                        )
                        return
            self._verify_seq += 1
            rec["id"] = self._verify_seq
            self._pending_out.append(rec)
            if len(self._pending_out) > 30:
                self._pending_out = self._pending_out[-30:]

    def _expire_verifications(self):
        now = time.monotonic()
        expired = []
        with self._lock:
            if not self._pending_out:
                return
            remaining = []
            for rec in self._pending_out:
                if now >= rec["deadline"]:
                    expired.append(rec)
                else:
                    remaining.append(rec)
            self._pending_out = remaining
            for rec in expired:
                buf = self._outgoing_buffer.get(rec["target"]) or ()
                actual = [
                    e["raw"] for e in buf
                    if self._entry_after_since(e, rec["since"], rec["created_ts"])
                ]
                if actual:
                    shown = " / ".join(_preview(a or "[非文本]", 40) for a in actual[:2])
                    self._log(
                        f"⚠️ [读库核对] 未看到预期回复入库【{rec['target']}】："
                        f"预期「{_preview(rec['expected'], 40)}」，实际新增发出「{shown}」"
                    )
                else:
                    self._log(
                        f"⚠️ [读库核对] 超时未在数据库中看到回复入库【{rec['target']}】："
                        f"「{_preview(rec['expected'], 40)}」"
                    )

    # -- 同步读库发送验收（文字/照片通用，替代事后像素猜测） --------------------
    def can_verify_outgoing(self, display: str) -> bool:
        """当前读库链路是否可用于对 display 做同步发送验收。"""
        try:
            return bool(
                self._healthy
                and self.verify_outgoing
                and self._wxid
                and self._dec_paths
                and self._resolve_target_wxid(display)
            )
        except Exception:
            return False

    def _resolve_target_wxid(self, display: str) -> str:
        with self._lock:
            targets = dict(self._targets)
        s = str(display or "").strip()
        if not s:
            return ""
        if s in targets:
            return str(targets[s] or "")
        norm = self._norm_name(s)
        for name, wxid in targets.items():
            if self._norm_name(name) == norm:
                return str(wxid or "")
        return ""

    def _list_msg_tables(self, con) -> list[str]:
        out = []
        for (name,) in con.execute("select name from sqlite_master where type='table'"):
            if isinstance(name, str) and name.startswith("Msg_") and re.match(r"^[A-Za-z0-9_]+$", name):
                out.append(name)
        return out

    def capture_outgoing_snapshot(self, display: str) -> dict | None:
        """发送前抓取所有会话表的 local_id 上限快照，供发送后精确增量比对。"""
        if not self.can_verify_outgoing(display):
            return None
        wxid = self._resolve_target_wxid(display)
        target_table = self._table_for(wxid)
        snap = {
            "tables": {},
            "target_table": target_table,
            "epoch_ts": time.time(),
            "ts": time.monotonic(),
        }
        with self._db_io_lock:
            self._refresh_message_dbs(force=False)
            for rel in list(self._msg_rels):
                path = self._dec_paths.get(rel)
                if not path:
                    continue
                shard = os.path.basename(rel)
                con = self._ro_connect(path)
                try:
                    for table in self._list_msg_tables(con):
                        row = con.execute(f'SELECT max(local_id) AS m FROM "{table}"').fetchone()
                        snap["tables"][f"{shard}|{table}"] = int(row["m"] or 0) if row else 0
                finally:
                    con.close()
        return snap

    def _query_new_self_sent(self, snap: dict, target_table: str) -> list[dict]:
        """查出快照之后所有「我自己发出」的新入库行（跨全部会话表，含串发检测）。"""
        found = []
        cutoff_ts = int(snap["epoch_ts"]) - 2
        with self._db_io_lock:
            self._refresh_message_dbs(force=False)
            for rel in list(self._msg_rels):
                path = self._dec_paths.get(rel)
                if not path:
                    continue
                shard = os.path.basename(rel)
                con = self._ro_connect(path)
                try:
                    names = self._read_name2id(con)
                    self_ids = {rid for rid, uname in names.items() if uname == self._wxid}
                    if not self_ids:
                        continue
                    for table in self._list_msg_tables(con):
                        since_lid = int(snap["tables"].get(f"{shard}|{table}", 0))
                        rows = con.execute(
                            f'SELECT local_id, server_id, local_type, real_sender_id, create_time, '
                            f'message_content, compress_content FROM "{table}" '
                            f'WHERE local_id > ? AND create_time >= ? ORDER BY local_id ASC',
                            (since_lid, cutoff_ts),
                        ).fetchall()
                        for r in rows:
                            if int(r["real_sender_id"] or 0) not in self_ids:
                                continue
                            mtype = normalize_local_type(r["local_type"])
                            content = decode_content(r["message_content"], r["compress_content"])
                            norm = normalize_compare(content) if mtype == 1 else ""
                            found.append({
                                "shard": shard,
                                "table": table,
                                "is_target": table == target_table,
                                "local_id": int(r["local_id"] or 0),
                                "mtype": mtype,
                                "norm": norm,
                                "raw": content,
                                "create_time": int(r["create_time"] or 0),
                            })
                finally:
                    con.close()
        return found

    def wait_outgoing(self, display: str, kind: str, text: str | None,
                      snap: dict | None, timeout: float = 3.5, poll_interval: float = 0.15) -> dict:
        """同步等待刚发出的文字/照片写入微信数据库。

        返回 {"status": "ok" | "timeout" | "unavailable" | "misdirected", ...}。
        - ok: 目标会话表游标之后出现了匹配的正文（kind=text, local_type=1）或图片（kind=image, local_type=3）
        - misdirected: 目标会话未出现，但在其他会话表里发现了本次内容（文字精确命中或新发图片），疑似串发
        - timeout: 超时仍未确认入库（调用方应回退到原有像素/输入框验收，不可单凭此判失败重发）
        """
        if not snap or not self.can_verify_outgoing(display):
            return {"status": "unavailable"}
        target_table = snap.get("target_table") or self._table_for(self._resolve_target_wxid(display))
        expected_norm = normalize_compare(text) if (kind != "image" and text) else ""
        if kind != "image" and not expected_norm:
            return {"status": "unavailable"}

        started = time.monotonic()
        deadline = started + max(0.2, float(timeout))
        interval = max(0.05, float(poll_interval))
        misdirect_candidates = []
        last_err = None

        while True:
            try:
                entries = self._query_new_self_sent(snap, target_table)
                last_err = None
            except Exception as e:
                entries = []
                last_err = e

            target_text_other = []
            for entry in entries:
                if entry["is_target"]:
                    if kind == "image" and entry["mtype"] == 3:
                        return {"status": "ok", "entry": entry,
                                "elapsed": round(time.monotonic() - started, 3)}
                    if kind != "image" and entry["mtype"] == 1 and entry["norm"] == expected_norm:
                        return {"status": "ok", "entry": entry,
                                "elapsed": round(time.monotonic() - started, 3)}
                else:
                    # 串发线索收集：只把精确匹配的文字或新增图片列为疑似误发
                    if kind == "image" and entry["mtype"] == 3:
                        misdirect_candidates.append(entry)
                    elif kind != "image" and entry["mtype"] == 1 and entry["norm"] == expected_norm:
                        misdirect_candidates.append(entry)
                    elif entry["mtype"] == 1 and entry["norm"]:
                        target_text_other.append(entry)

            # 文字存在时若目标表出现了「只发出去一小段/异常字符」但内容不一致，先等满短窗口确认无后续完整提交
            now = time.monotonic()
            # 精确串发立即上报；非精确的新增图片在确认目标表确实没收到后于窗口末段上报，避免用户同时手发图片误报
            for m in misdirect_candidates:
                if kind != "image":
                    return {"status": "misdirected", "entry": m,
                            "elapsed": round(time.monotonic() - started, 3)}
            if misdirect_candidates and (now - started) >= min(0.8, timeout * 0.4):
                return {"status": "misdirected", "entry": misdirect_candidates[0],
                        "elapsed": round(time.monotonic() - started, 3)}

            if now >= deadline:
                res = {"status": "timeout", "elapsed": round(now - started, 3)}
                if last_err is not None:
                    res["error"] = str(last_err)
                if target_text_other:
                    res["unexpected_target_text"] = target_text_other[-1]["raw"]
                return res
            time.sleep(min(interval, max(0.01, deadline - now)))
