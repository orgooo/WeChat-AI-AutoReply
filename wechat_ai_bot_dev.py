import os
import sys
import time
import json
import math
import re
import hashlib
import hmac
import io
import ctypes
import struct
import queue
import socket
import subprocess
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import OrderedDict, Counter
from datetime import datetime
from ctypes import wintypes
import numpy as np
from PIL import Image, ImageGrab
import requests
import pyperclip
from rapidocr_onnxruntime import RapidOCR

try:
    import media_vision as mv_engine
except Exception:
    mv_engine = None

try:
    from wx4_db.receiver import (
        WeChatDbReceiver as _WeChatDbReceiver,
        load_db_source_config as _load_db_source_config,
        DB_SOURCE_CONFIG_FILE as _DB_SOURCE_CONFIG_FILE,
    )
    _DB_SOURCE_IMPORT_ERROR = None
except Exception as _db_import_err:
    _WeChatDbReceiver = None
    _load_db_source_config = None
    _DB_SOURCE_CONFIG_FILE = "wechat_db_source.json"
    _DB_SOURCE_IMPORT_ERROR = _db_import_err

# =============================================================================
# 0. WIN32 API DEFINITIONS & DESKTOP BINDING (Explicit 64-bit Win32 Prototypes)
# =============================================================================
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
except Exception:
    shcore = None

# 显式声明 64 位安全的 Win32 函数签名，防止 HANDLE/HWND/HDC/HBITMAP 被截断为 32 位 c_int
user32.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenDesktopW.restype = wintypes.HANDLE
user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
user32.SetThreadDesktop.restype = wintypes.BOOL
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.restype = wintypes.BOOL
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.GetWindowDC.argtypes = [wintypes.HWND]
user32.GetWindowDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.c_void_p]
user32.GetWindowPlacement.restype = wintypes.BOOL
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, ctypes.c_ssize_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
user32.SwitchToThisWindow.restype = None
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
]
user32.SendMessageTimeoutW.restype = ctypes.c_size_t
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
user32.keybd_event.restype = None
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetKeyboardState.argtypes = [ctypes.c_void_p]
user32.GetKeyboardState.restype = wintypes.BOOL
user32.SetKeyboardState.argtypes = [ctypes.c_void_p]
user32.SetKeyboardState.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
try:
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.GetDpiForWindow.restype = wintypes.UINT
except AttributeError:
    pass

gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.GetDeviceCaps.restype = ctypes.c_int
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE

try:
    if shcore is not None:
        shcore.SetProcessDpiAwareness(2) # Per-monitor DPI aware
    else:
        user32.SetProcessDPIAware()
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

def ensure_default_desktop():
    try:
        h_desk = user32.OpenDesktopW("Default", 0, False, 0x01FF)
        if h_desk:
            user32.SetThreadDesktop(h_desk)
            user32.CloseDesktop(h_desk)
    except Exception:
        pass

ensure_default_desktop()

# =============================================================================
# 1. CONSTANTS & SYSTEM PATHS
# =============================================================================
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, "wechat_config_dev.json")
DB_SOURCE_CONFIG_FILE = os.path.join(BASE_DIR, _DB_SOURCE_CONFIG_FILE)
PID_FILE = os.path.join(BASE_DIR, "wechat_bot_dev.pid")
LOG_FILE = os.path.join(BASE_DIR, "wechat_bot_dev.log")

try:
    if sys.stdout:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if sys.stderr:
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

LOG_MAX_BYTES = 5 * 1024 * 1024  # 单日志文件上限 5MB
LOG_BACKUP_COUNT = 3
_LOG_ROTATE_CHECK_CNT = 0

def _rotate_log_if_needed():
    global _LOG_ROTATE_CHECK_CNT
    _LOG_ROTATE_CHECK_CNT += 1
    if _LOG_ROTATE_CHECK_CNT % 50 != 1:
        return
    try:
        if not os.path.exists(LOG_FILE) or os.path.getsize(LOG_FILE) < LOG_MAX_BYTES:
            return
        for idx in range(LOG_BACKUP_COUNT, 0, -1):
            src = LOG_FILE if idx == 1 else f"{LOG_FILE}.{idx - 1}"
            dst = f"{LOG_FILE}.{idx}"
            if os.path.exists(src):
                try:
                    os.replace(src, dst)
                except Exception:
                    pass
    except Exception:
        pass

def log(msg):
    timestamp = time.strftime("[%Y-%m-%d %H:%M:%S]")
    line = f"{timestamp} {msg}"
    try:
        print(line, flush=True)
    except Exception:
        try:
            print(line.encode("gbk", errors="ignore").decode("gbk"), flush=True)
        except Exception:
            pass
    try:
        _rotate_log_if_needed()
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass

def _resolve_ocr_model_paths():
    models_dir = os.path.join(BASE_DIR, "models")
    if not os.path.exists(models_dir):
        models_dir = os.path.join(BASE_DIR, "_internal", "models")
    det_model = os.path.join(models_dir, "ch_PP-OCRv4_det_infer.onnx")
    cls_model = os.path.join(models_dir, "ch_ppocr_mobile_v2.0_cls_infer.onnx")
    rec_model = os.path.join(models_dir, "ch_PP-OCRv4_rec_infer.onnx")
    if os.path.exists(det_model) and os.path.exists(rec_model):
        return det_model, cls_model, rec_model
    return None

# ONNX Runtime 默认会用满所有 CPU 核心（intra_op_num_threads=-1）并在每次推理时
# 让工作线程忙等自旋；本机双 OCR 引擎共 6 个 session（~96 线程），实测空载 CPU 飙到
# 1500%~1800%。OCR 输入都是小图，单线程反而更快（实测单次耗时 1.08s vs 1.19s，
# CPU 时间 0.77s vs 11.5s），因此所有 session 固定 1 个线程。
_OCR_THREAD_KWARGS = dict(intra_op_num_threads=1, inter_op_num_threads=1)

def init_ocr():
    paths = _resolve_ocr_model_paths()
    if paths:
        try:
            return RapidOCR(det_model_path=paths[0], cls_model_path=paths[1], rec_model_path=paths[2], **_OCR_THREAD_KWARGS)
        except Exception:
            pass
    return RapidOCR(**_OCR_THREAD_KWARGS)

def init_ocr_wide():
    """宽扁 ROI 专用引擎：检测阶段 limit_type=max，不再把小图强行放大到 736px 短边。

    顶栏/侧栏 2x 放大后的宽条 ROI 用主引擎会因 min 策略被再放大 3~4 倍，既慢又无益；
    此引擎保持原尺寸（上限 1280），顶栏识别快 2~4 倍且准确率不降。
    """
    kwargs = dict(det_limit_type="max", det_limit_side_len=1280, **_OCR_THREAD_KWARGS)
    paths = _resolve_ocr_model_paths()
    if paths:
        try:
            return RapidOCR(det_model_path=paths[0], cls_model_path=paths[1], rec_model_path=paths[2], **kwargs)
        except Exception:
            pass
    try:
        return RapidOCR(**kwargs)
    except Exception:
        return ocr_engine

class _PaddleOCRVLEngineProxy:
    """PaddleOCR-VL-1.8 客户端适配器：对接本机 .venv_paddleocr 后台推理 worker（127.0.0.1 回环 IPC）。

    对外暴露与 RapidOCR 一致的 `__call__(inp, use_cls=False) -> (res_list, elapse)`，
    res_list 元素为 [四点坐标框, 文本, float置信度]，因此 ocr_header / ocr_sidebar / reocr_box
    等所有调用 `_ocr_engine_call` 的位置零改动即可切换。
    带超时熔断回退：连续异常自动回退本地 RapidOCR，避免 VLM 慢推理拖死实时扫描主循环。
    """

    _accepts_pil = True  # 标记：_ocr_engine_call 直接传 PIL，不必转 RGB ndarray 再转回（省一次整图拷贝）

    def __init__(self, port=18099, timeout=30.0, auto_spawn=True, model_dir="", worker_script="", venv_python="", cpu_threads=4, llama_port=8118, ngl=99, device="Vulkan1", max_new_tokens=1024):
        self.port = int(port)
        self.timeout = float(timeout)
        self.auto_spawn = bool(auto_spawn)
        self.model_dir = str(model_dir or "")
        self.worker_script = str(worker_script or "")
        self.venv_python = str(venv_python or "")
        self.cpu_threads = int(cpu_threads or 4)
        self.llama_port = int(llama_port or 8118)
        self.ngl = int(ngl if ngl is not None else 99)
        self.device = str(device or "")
        self.max_new_tokens = int(max_new_tokens or 1024)
        self._http = requests.Session()
        self._http.trust_env = False  # 回环 IPC 强制直连，绝不走系统/沙箱代理
        self._spawn_lock = threading.Lock()
        self._last_spawn = 0.0
        self._fail_streak = 0
        self._disabled_until = 0.0
        self._fallback = None
        self._fallback_lock = threading.Lock()
        self._last_warn = 0.0
        # 完全相同像素的 ROI 再次识别直接命中本机缓存（贪心解码结果确定，零精度损失）：
        # 跳过 PNG 编码 + HTTP + 模型推理，重复气泡/输入框/表情气泡在后续扫描中 ~0ms 返回
        self._result_cache = OrderedDict()
        self._result_cache_max = 48
        self._result_cache_lock = threading.Lock()
        self._last_vl_empty_fb_log = 0.0

    @staticmethod
    def _clone_items(items):
        return [([list(pt) for pt in box], str(txt), float(sc)) for box, txt, sc in (items or [])]

    def _cache_get(self, key):
        with self._result_cache_lock:
            hit = self._result_cache.get(key)
            if hit is None:
                return None
            self._result_cache.move_to_end(key)
            return hit

    def _cache_put(self, key, items):
        # 绝不缓存空结果：VL 偶发漏字/瞬态失败写空进缓存后，ROI 像素不变就会永远命中空列表
        if not items:
            return
        snap = self._clone_items(items)
        with self._result_cache_lock:
            self._result_cache[key] = snap
            self._result_cache.move_to_end(key)
            while len(self._result_cache) > self._result_cache_max:
                self._result_cache.popitem(last=False)

    def _log_warn(self, msg):
        now = time.monotonic()
        if now - self._last_warn >= 10.0:
            self._last_warn = now
            try:
                log(msg)
            except Exception:
                pass

    def _get_fallback(self):
        with self._fallback_lock:
            if self._fallback is None:
                self._fallback = _init_local_rapid_ocr()
            return self._fallback

    def _fallback_run(self, inp, use_cls=False):
        fb = self._get_fallback()
        if fb is None:
            return ([], 0.0)
        try:
            arr = np.array(inp.convert("RGB")) if hasattr(inp, "convert") else inp
            try:
                res, el = fb(arr, use_cls=use_cls)
            except TypeError:
                res, el = fb(arr)
            return (res or [], el if isinstance(el, (int, float)) else 0.0)
        except Exception as e:
            self._log_warn(f"⚠️ [OCR兜底] 本地 RapidOCR 兜底异常: {e}")
            return ([], 0.0)

    def _candidate_roots(self):
        roots = []
        if getattr(sys, "frozen", False):
            roots.append(os.path.dirname(sys.executable))
        roots.append(BASE_DIR)
        try:
            roots.append(os.path.dirname(os.path.abspath(__file__)))
        except Exception:
            pass
        roots.append(r"C:\code\WeChat-AI-AutoReply")
        out = []
        for r in roots:
            if r and r not in out:
                out.append(r)
        return out

    def _resolve_worker_paths(self):
        script = self.worker_script
        pyw = self.venv_python
        for root in self._candidate_roots():
            if not script:
                cand = os.path.join(root, "paddle_vl_ocr_worker.py")
                if os.path.isfile(cand):
                    script = cand
            if not pyw:
                cand = os.path.join(root, ".venv_paddleocr", "Scripts", "python.exe")
                if os.path.isfile(cand):
                    pyw = cand
        return pyw, script

    def _worker_port_open(self):
        try:
            with socket.create_connection(("127.0.0.1", int(self.port)), timeout=0.4):
                return True
        except Exception:
            return False

    def _ensure_worker(self):
        if not self.auto_spawn:
            return
        # 端口已有 worker 监听（即使模型还在加载、/health 尚未 ready）时绝不重复拉起，
        # 避免启动瞬间主循环/预热/发送重试并发拉起多个 worker 争抢 18099 端口和 llama-server。
        if self._worker_port_open():
            return
        now = time.monotonic()
        if now - self._last_spawn < 25.0:
            return
        with self._spawn_lock:
            if now - self._last_spawn < 25.0:
                return
            self._last_spawn = now
        pyw, script = self._resolve_worker_paths()
        if not pyw or not script:
            self._log_warn("⚠️ [PaddleOCR-VL] 未找到 .venv_paddleocr 解释器或 worker 脚本，使用 RapidOCR 兜底")
            return
        try:
            log_dir = os.path.dirname(os.path.abspath(LOG_FILE)) if "LOG_FILE" in globals() else self._candidate_roots()[0]
            os.makedirs(log_dir, exist_ok=True)
            lf = open(os.path.join(log_dir, "paddle_vl_worker.log"), "ab")
            cmd = [
                pyw, script, "--port", str(self.port),
                "--llama-port", str(self.llama_port),
                "--ngl", str(self.ngl),
                "--max-new-tokens", str(self.max_new_tokens),
            ]
            if self.device:
                cmd += ["--device", self.device]
            if self.model_dir:
                cmd += ["--model-dir", self.model_dir]
            subprocess.Popen(
                cmd,
                cwd=os.path.dirname(script),
                stdin=subprocess.DEVNULL,
                stdout=lf,
                stderr=lf,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            self._log_warn(f"🚀 [PaddleOCR-VL] 已自动拉起本地 PaddleOCR-VL-1.8 推理 worker（端口 {self.port}）")
        except Exception as e:
            self._log_warn(f"⚠️ [PaddleOCR-VL] 自动拉起 worker 失败: {e}")

    def is_ready(self):
        try:
            r = self._http.get(f"http://127.0.0.1:{self.port}/health", timeout=1.0)
            if r.status_code == 200:
                j = r.json()
                return bool(j.get("ready")), str(j.get("error") or "")
        except Exception:
            pass
        return False, ""

    def warmup(self, timeout=180):
        """等待 worker 加载完成（用于启动自检或切换前预检）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, err = self.is_ready()
            if ready:
                return True, ""
            if err:
                return False, err
            self._ensure_worker()
            time.sleep(2.0)
        return False, "worker 就绪等待超时"

    def __call__(self, inp, use_cls=False):
        t_start = time.monotonic()
        if time.monotonic() < self._disabled_until:
            return self._fallback_run(inp, use_cls)
        try:
            from PIL import Image as _PILImage
            if isinstance(inp, _PILImage.Image):
                im = inp.convert("RGB") if inp.mode != "RGB" else inp
            elif isinstance(inp, np.ndarray):
                im = _PILImage.fromarray(inp).convert("RGB")
            else:
                raise ValueError(f"不支持的输入类型 {type(inp)}")
            w0, h0 = im.size
            if w0 < 4 or h0 < 4:
                return ([], 0.0)
            # 像素级精确指纹：同一 ROI 像素完全一致 => OCR 结果必然一致，可安全缓存复用
            cache_key = (w0, h0, hashlib.blake2b(im.tobytes(), digest_size=16).digest())
            cached = self._cache_get(cache_key)
            if cached is not None:
                self._fail_streak = 0
                return self._clone_items(cached), round(time.monotonic() - t_start, 4)
            buf = io.BytesIO()
            # compress_level=1 与默认 6 像素完全一致（无损），编码速度更快
            im.save(buf, format="PNG", compress_level=1)
            png_bytes = buf.getvalue()
            if not png_bytes:
                return self._fallback_run(inp, use_cls)
            r = self._http.post(
                f"http://127.0.0.1:{self.port}/ocr",
                params={"mode": "spotting"},
                data=png_bytes,
                headers={"Content-Type": "application/octet-stream"},
                timeout=self.timeout,
            )
            if r.status_code == 200:
                j = r.json()
                if j.get("ok") and not j.get("busy"):
                    out = []
                    for item in j.get("items") or []:
                        if isinstance(item, (list, tuple)) and len(item) >= 3:
                            out.append((item[0], str(item[1]), float(item[2])))
                    if out:
                        self._fail_streak = 0
                        self._cache_put(cache_key, out)
                        el = j.get("elapsed")
                        return self._clone_items(out), (float(el) if isinstance(el, (int, float)) else 0.0)
                    # VL 返回空但 ROI 明显有墨迹/对比度（非纯空白底）时，用本地 RapidOCR 快速补一次，
                    # 避免 VLM 偶发漏字直接演变成「顶栏未识别到标题 / 列表找不到目标」误判熔断。
                    self._fail_streak = 0
                    try:
                        gray_std = float(np.asarray(im.convert("L")).std())
                    except Exception:
                        gray_std = 99.0
                    if gray_std >= 6.0:
                        fb_res, fb_el = self._fallback_run(im, use_cls)
                        if fb_res:
                            now_m = time.monotonic()
                            if now_m - self._last_vl_empty_fb_log >= 30.0:
                                self._last_vl_empty_fb_log = now_m
                                try:
                                    log(f"🔄 [OCR补充识别] PaddleOCR-VL 本次返回空但画面有内容，RapidOCR 补充识别到 {len(fb_res)} 行文本")
                                except Exception:
                                    pass
                            self._cache_put(cache_key, fb_res)
                            return fb_res, fb_el
                    return ([], 0.0)
            # 503（模型加载中 / predict busy）或异常 JSON：走下面兜底分支，不写缓存
            self._fail_streak += 1
            if r.status_code == 503:
                # 模型仍在加载中，尝试拉起后走兜底，不触发熔断
                self._ensure_worker()
            elif self._fail_streak >= 2:
                self._disabled_until = time.monotonic() + 60.0
                self._log_warn("⚠️ [PaddleOCR-VL] 连续超时/失败，熔断 60s 回退本地 RapidOCR（不影响实时收发）")
        except Exception as e:
            self._fail_streak += 1
            self._ensure_worker()
            if self._fail_streak >= 2:
                self._disabled_until = time.monotonic() + 60.0
                self._log_warn(f"⚠️ [PaddleOCR-VL] 请求异常({type(e).__name__})，熔断 60s 回退本地 RapidOCR")
            else:
                self._log_warn(f"⚠️ [PaddleOCR-VL] 单次请求失败({type(e).__name__})，本次先用 RapidOCR 兜底")
        return self._fallback_run(inp, use_cls)


def _init_local_rapid_ocr():
    paths = _resolve_ocr_model_paths()
    if paths:
        try:
            return RapidOCR(det_model_path=paths[0], cls_model_path=paths[1], rec_model_path=paths[2], **_OCR_THREAD_KWARGS)
        except Exception:
            pass
    return RapidOCR(**_OCR_THREAD_KWARGS)


def _read_config_ocr_backend():
    """在 load_config 定义之前读取 OCR 后端配置（模块导入阶段用）。"""
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            cfg = json.load(f)
        if isinstance(cfg, dict):
            return str(cfg.get("ocr_backend") or "rapidocr").strip().lower(), cfg
    except Exception:
        pass
    return "rapidocr", {}


# Initialize OCR engine: 支持 rapidocr（默认）或 paddleocr_vl（PaddleOCR-VL-1.8 本地 worker）
_BACKEND_NAME, _BACKEND_CFG = _read_config_ocr_backend()
ocr_engine = None
ocr_engine_wide = None
_rapid_main_cache = None
if _BACKEND_NAME in ("paddleocr_vl", "paddleocr-vl", "paddleocr_vl_1.8"):
    _vl_cfg = _BACKEND_CFG.get("paddleocr_vl") if isinstance(_BACKEND_CFG.get("paddleocr_vl"), dict) else {}
    _vl_engine = _PaddleOCRVLEngineProxy(
        port=int(_vl_cfg.get("port", 18099)),
        timeout=float(_vl_cfg.get("timeout_seconds", 30.0)),
        auto_spawn=bool(_vl_cfg.get("auto_spawn", True)),
        model_dir=str(_vl_cfg.get("model_dir") or ""),
        worker_script=str(_vl_cfg.get("worker_script") or ""),
        venv_python=str(_vl_cfg.get("venv_python") or ""),
        cpu_threads=int(_vl_cfg.get("cpu_threads", 4)),
        llama_port=int(_vl_cfg.get("llama_port", 8118)),
        ngl=int(_vl_cfg.get("ngl", 99)),
        device=str(_vl_cfg.get("device") or "Vulkan1"),
        max_new_tokens=int(_vl_cfg.get("max_new_tokens", 1024)),
    )
    ocr_engine = _vl_engine
    ocr_engine_wide = _vl_engine
else:
    ocr_engine = init_ocr()
    ocr_engine_wide = init_ocr_wide()

# =============================================================================
# 2. CONFIGURATION & STATE MANAGEMENT
# =============================================================================
_STATE_CACHE_MAX = 200
LAST_PROCESSED_SIGNATURE = OrderedDict()
# 已转发到 webhook 的消息签名（与会话目标绑定），防止同一批消息重复推送
LAST_FORWARDED_SIGNATURE = OrderedDict()
LAST_CLICKED_CANDIDATE_TIME = OrderedDict()
VOICE_CONVERTED_CACHE = {}
LAST_CHAT_HASH = None
LAST_SIDEBAR_HASH = None
LAST_HEADER_HASH = None
LAST_FULL_SCAN_TIME = 0
LAST_LAYOUT_KEY = None
LAST_HEADER_OCR = None
LAST_SIDEBAR_OCR = None
LAST_CHAT_OCR = None
# 聊天区解析结果缓存：屏幕静止时复用上一次气泡解析，避免每 0.5s 重复做气泡检测/补识别 OCR
LAST_PARSED_CHAT_KEY = None
LAST_PARSED_CHAT_BUBBLES = None
_LAST_CALIBRATED_LOG_KEY = None
_LAST_CALIBRATED_VALUES = None
# 微信被最小化时的“暂停监听”边沿标记（只用于避免重复刷日志）
_WECHAT_ICONIC_PAUSED = False

def _lru_set(od, key, val, max_size=_STATE_CACHE_MAX):
    """有界 LRU 字典写入，防止长时挂机内存无限增长"""
    if isinstance(od, OrderedDict):
        od[key] = val
        od.move_to_end(key)
        while len(od) > max_size:
            od.popitem(last=False)
    else:
        od[key] = val

def reset_scan_caches(chat_only=False):
    """重置分轨像素哨兵与 ROI OCR 缓存，确保切窗或语音转写后下周期必触发新鲜识别"""
    global LAST_CHAT_HASH, LAST_SIDEBAR_HASH, LAST_HEADER_HASH, LAST_FULL_SCAN_TIME
    global LAST_HEADER_OCR, LAST_SIDEBAR_OCR, LAST_CHAT_OCR
    global LAST_PARSED_CHAT_KEY, LAST_PARSED_CHAT_BUBBLES
    global _HEADER_OCR_CACHE
    _HEADER_OCR_CACHE = None
    LAST_CHAT_HASH = None
    LAST_CHAT_OCR = None
    LAST_PARSED_CHAT_KEY = None
    LAST_PARSED_CHAT_BUBBLES = None
    LAST_FULL_SCAN_TIME = 0
    if not chat_only:
        LAST_SIDEBAR_HASH = None
        LAST_HEADER_HASH = None
        LAST_SIDEBAR_OCR = None
        LAST_HEADER_OCR = None

_LAST_GOOD_CONFIG = None
_LAST_CONFIG_SIG = None
_CONFIG_FAIL_CACHE = {"sig": None, "at": 0.0}
_CONFIG_WARN = {"at": 0.0, "msg": ""}


def _config_warn_throttled(msg):
    """配置文件读取失败告警：同内容 30s 内只打一次，避免主循环每轮刷屏。"""
    now = time.time()
    if msg != _CONFIG_WARN["msg"] or now - _CONFIG_WARN["at"] >= 30.0:
        _CONFIG_WARN["msg"] = msg
        _CONFIG_WARN["at"] = now
        log(msg)


def load_config():
    global _LAST_GOOD_CONFIG, _LAST_CONFIG_SIG
    if os.path.exists(CONFIG_FILE):
        try:
            st = os.stat(CONFIG_FILE)
            cur_sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            cur_sig = None

        if cur_sig is not None and cur_sig == _LAST_CONFIG_SIG and _LAST_GOOD_CONFIG is not None:
            return _LAST_GOOD_CONFIG

        # 同一份坏文件 2 秒内不重复 3 次重试（避免每轮主循环被 sleep 拖慢）
        now = time.time()
        if (
            cur_sig is not None
            and cur_sig == _CONFIG_FAIL_CACHE["sig"]
            and now - _CONFIG_FAIL_CACHE["at"] < 2.0
        ):
            if _LAST_GOOD_CONFIG is not None:
                return _LAST_GOOD_CONFIG
        else:
            load_err = None
            for attempt in range(3):
                try:
                    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    if isinstance(loaded, dict):
                        _LAST_GOOD_CONFIG = loaded
                        _CONFIG_FAIL_CACHE["sig"] = None
                        try:
                            st_after = os.stat(CONFIG_FILE)
                            _LAST_CONFIG_SIG = (st_after.st_mtime_ns, st_after.st_size)
                        except OSError:
                            _LAST_CONFIG_SIG = cur_sig
                        return loaded
                    load_err = f"顶层不是 JSON 对象（{type(loaded).__name__}）"
                    break
                except Exception as e:
                    load_err = f"{type(e).__name__}: {e}"
                    if attempt < 2:
                        time.sleep(0.03 * (attempt + 1))
            _CONFIG_FAIL_CACHE["sig"] = cur_sig
            _CONFIG_FAIL_CACHE["at"] = time.time()
            if _LAST_GOOD_CONFIG is not None:
                _config_warn_throttled(f"⚠️ [配置] 读取 wechat_config_dev.json 失败（{load_err}），沿用上次有效配置")
                return _LAST_GOOD_CONFIG
            _config_warn_throttled(f"⚠️ [配置] 读取 wechat_config_dev.json 失败（{load_err}），使用内置默认配置")
    else:
        _config_warn_throttled("⚠️ [配置] 未找到 wechat_config_dev.json，使用内置默认配置")
    return {
        "whitelist_mode": True,
        # 默认白名单（无配置文件时开箱即用）
        "whitelist": ["帅帅帅帅帅啊"],
        "blacklist": ["文件传输助手", "微信团队", "订阅号", "公众号", "服务号"],
        "ignored_keywords": ["按住鼠标", "语音输入文字", "按住说话", "按Enter发送", "发送(S)"],
        "check_interval_seconds": 0.5,
        "enable_image_vision": True,
        "enable_voice_to_text": False,
        "webhook": {"enabled": False, "url": "", "secret": "", "timeout_seconds": 3},
    }

_CFG_WARNED = set()

def cfg_float(dct, key, default):
    """健壮读取非负有限数字配置项：非法/NaN/Inf/负数/缺失时回退默认值，每个键只告警一次防刷屏"""
    try:
        raw = dct.get(key, default)
        if raw is None or isinstance(raw, bool):
            raise ValueError("invalid type")
        val = float(raw)
        if not math.isfinite(val) or val < 0.0:
            raise ValueError("out of range")
        return val
    except Exception:
        if key not in _CFG_WARNED:
            _CFG_WARNED.add(key)
            log(f"⚠️ [配置项无效] {key} 不是合法非负数字，已回退默认值 {default}")
        return float(default)

# =============================================================================
# 3. DPI & PHYSICAL LAYOUT ENGINE (WINDOW-SIZE INVARIANT)
# =============================================================================
def get_dpi_scale():
    hdc = None
    try:
        hdc = user32.GetDC(None)
        if not hdc:
            return 1.0
        log_w = gdi32.GetDeviceCaps(hdc, 8)  # HORZRES
        phys_w = gdi32.GetDeviceCaps(hdc, 118) # DESKTOPHORZRES
        scale = phys_w / float(log_w) if log_w else 1.0
        return scale if scale > 0 else 1.0
    except Exception:
        return 1.0
    finally:
        if hdc:
            try:
                user32.ReleaseDC(None, hdc)
            except Exception:
                pass

def get_window_dpi_scale(hwnd=None):
    """优先获取目标窗口所在显示器的实时 DPI 缩放比例（支持多屏异 DPI），失败回退主屏 DPI"""
    if hwnd:
        try:
            dpi = int(user32.GetDpiForWindow(hwnd) or 0)
            if dpi >= 96:
                return max(1.0, min(3.0, dpi / 96.0))
        except Exception:
            pass
    try:
        return max(1.0, min(3.0, float(get_dpi_scale() or 1.0)))
    except Exception:
        return 1.0

def _find_vertical_divider(arr_rgb, x_min, x_max, y_min, y_max, fallback_x):
    """基于垂直连续灰度边缘投影精准定位 1px 竖向分割线（兼容浅色/深色主题与步进色块边界）"""
    H, W = arr_rgb.shape[:2]
    x_min = max(2, int(x_min))
    x_max = min(W - 3, int(x_max))
    y_min = max(0, int(y_min))
    y_max = min(H, int(y_max))
    if x_max - x_min < 8 or y_max - y_min < 60:
        return None

    step_y = 4 if (y_max - y_min) >= 320 else 2
    sub = arr_rgb[y_min:y_max:step_y, x_min - 1:x_max + 2]
    g = (
        sub[:, :, 0].astype(np.int16) * 3
        + sub[:, :, 1].astype(np.int16) * 6
        + sub[:, :, 2].astype(np.int16) * 1
    ) // 10
    left_diff = np.abs(g[:, 1:-1] - g[:, :-2])
    right_diff = np.abs(g[:, 2:] - g[:, 1:-1])
    step_diff = np.abs(g[:, 2:] - g[:, :-2])
    edge = np.maximum(np.maximum(left_diff, right_diff), step_diff)
    continuity = np.mean(edge >= 4, axis=0)
    col_std = np.std(g[:, 1:-1], axis=0)
    mean_edge = np.mean(edge, axis=0)

    valid = (continuity >= 0.72) & (col_std <= 24.0)
    if not np.any(valid):
        return None

    xs = np.arange(x_min, x_max + 1, dtype=np.float32)
    scores = (
        continuity * 100.0
        - col_std * 0.35
        + np.minimum(mean_edge, 30.0) * 0.45
        - np.abs(xs - float(fallback_x)) / float(max(1, W)) * 6.0
    )
    scores = np.where(valid, scores, -1e9)
    return int(x_min + int(np.argmax(scores)))

def _find_horizontal_divider(arr_rgb, x_min, x_max, y_min, y_max, fallback_y, pick_last=False):
    """基于水平连续灰度边缘投影精准定位 1px 横向分割线（兼容浅色/深色主题与高分屏）

    pick_last=True 时取搜索区间内**最靠下**的合法分割线：聊天顶栏的真实下边界
    （微信 4.x 在标题栏下还有一条线，按分数会选错上面那条）。
    """
    H, W = arr_rgb.shape[:2]
    x_min = max(0, int(x_min))
    x_max = min(W, int(x_max))
    y_min = max(2, int(y_min))
    y_max = min(H - 3, int(y_max))
    if x_max - x_min < 80 or y_max - y_min < 8:
        return None

    step_x = 4 if (x_max - x_min) >= 320 else 2
    sub = arr_rgb[y_min - 1:y_max + 2, x_min:x_max:step_x]
    g = (
        sub[:, :, 0].astype(np.int16) * 3
        + sub[:, :, 1].astype(np.int16) * 6
        + sub[:, :, 2].astype(np.int16) * 1
    ) // 10
    top_diff = np.abs(g[1:-1, :] - g[:-2, :])
    bot_diff = np.abs(g[2:, :] - g[1:-1, :])
    step_diff = np.abs(g[2:, :] - g[:-2, :])
    edge = np.maximum(np.maximum(top_diff, bot_diff), step_diff)
    continuity = np.mean(edge >= 4, axis=1)
    row_std = np.std(g[1:-1, :], axis=1)
    mean_edge = np.mean(edge, axis=1)

    valid = (continuity >= 0.72) & (row_std <= 20.0)
    if not np.any(valid):
        return None

    if pick_last:
        # 只认接近整条横贯的 1px 分割线：微信 4.x 首条气泡顶边也可能落入顶栏搜索区间，
        # 但它只横跨部分聊天区（实测 continuity≈0.74、std≈19），不能当顶栏下边界，
        # 否则 header_h 偏大 → 顶栏 ROI 混入会话列表时间戳、侧栏 ROI 又裁掉首行昵称。
        strict = valid & (continuity >= 0.86) & (row_std <= 15.0)
        if np.any(strict):
            valid = strict
        return int(y_min + int(np.where(valid)[0].max()))

    ys = np.arange(y_min, y_max + 1, dtype=np.float32)
    scores = (
        continuity * 100.0
        - row_std * 0.35
        + np.minimum(mean_edge, 30.0) * 0.45
        - np.abs(ys - float(fallback_y)) / float(max(1, H)) * 6.0
    )
    scores = np.where(valid, scores, -1e9)
    return int(y_min + int(np.argmax(scores)))

def detect_wechat_dividers(arr_rgb, base_layout):
    """
    微信视觉分割线自动校准引擎（纯 NumPy，<2ms，零新增依赖）：
    自动定位 chat_start_x / sidebar_w / header_h / input_h 真实像素位置，
    完美适配手动拖拽分隔条、超宽屏/最大化及 200% DPI 场景；任意边界不达标即自动回退原比例。
    """
    global _LAST_CALIBRATED_LOG_KEY, _LAST_CALIBRATED_VALUES
    if arr_rgb is None or not isinstance(arr_rgb, np.ndarray) or arr_rgb.ndim != 3:
        return base_layout
    H, W = arr_rgb.shape[:2]
    if W < 500 or H < 400 or W != base_layout["total_w_px"] or H != base_layout["total_h_px"]:
        return base_layout

    sidebar_w = int(base_layout["sidebar_w"])
    chat_start_x = int(base_layout["chat_start_x"])
    header_h = int(base_layout["header_h"])
    input_h = int(base_layout["input_h"])
    calibrated_fields = []

    # 1. 校准会话列表与聊天区竖向分割线 (chat_start_x)
    det_chat_x = _find_vertical_divider(
        arr_rgb,
        x_min=max(180, int(0.10 * W)),
        x_max=min(W - 260, int(0.52 * W)),
        y_min=int(0.15 * H),
        y_max=int(0.90 * H),
        fallback_x=chat_start_x,
    )
    if det_chat_x is not None and 160 <= det_chat_x <= (W - 240):
        chat_start_x = det_chat_x
        calibrated_fields.append("chat_start_x")

    # 2. 校准最左功能图标栏与会话列表竖向分割线 (sidebar_w)
    det_sidebar_w = _find_vertical_divider(
        arr_rgb,
        x_min=max(36, int(0.025 * W)),
        x_max=min(chat_start_x - 110, max(160, int(0.12 * W))),
        y_min=int(0.15 * H),
        y_max=int(0.88 * H),
        fallback_x=sidebar_w,
    )
    if det_sidebar_w is not None and 36 <= det_sidebar_w <= (chat_start_x - 100):
        sidebar_w = det_sidebar_w
        calibrated_fields.append("sidebar_w")

    # 3. 校准顶栏标题与聊天气泡区横向分割线 (header_h)
    right_x1 = min(W - 40, chat_start_x + 20)
    right_x2 = max(right_x1 + 20, W - 20)
    det_header_y = _find_horizontal_divider(
        arr_rgb,
        x_min=right_x1,
        x_max=right_x2,
        y_min=max(36, int(0.04 * H)),
        y_max=min(220, int(0.16 * H)),
        fallback_y=header_h,
        pick_last=True,
    )
    if det_header_y is not None and 36 <= det_header_y <= int(0.20 * H):
        header_h = det_header_y
        calibrated_fields.append("header_h")

    # 4. 校准聊天气泡区与底部输入框横向分割线 (input_h = H - y_div)
    #    搜索窗口收紧到下半屏底部（0.60H 以下）且高度上限 0.38H：输入框实测约 0.23H
    #    （1118x809 下 input_h=187，分割线 y≈622）。2026-12-22 实测偶发把聊天气泡底边
    #    当成输入框分割线 → input_h=348（0.43H），导致输入框 ROI 上移到气泡区、点击落空、
    #    照片粘贴判定全失效。收窄后假分割线不再落入候选区间。
    det_input_y = _find_horizontal_divider(
        arr_rgb,
        x_min=right_x1,
        x_max=right_x2,
        y_min=max(header_h + 150, int(0.60 * H)),
        y_max=H - max(70, int(0.08 * H)),
        fallback_y=H - input_h,
    )
    if det_input_y is not None:
        cand_input_h = H - det_input_y
        if max(70, int(0.08 * H)) <= cand_input_h <= int(0.38 * H) and (header_h + cand_input_h) < (H - 140):
            input_h = cand_input_h
            calibrated_fields.append("input_h")

    # 最终几何一致性护栏
    if not (sidebar_w < chat_start_x - 100 and chat_start_x < W - 220 and (header_h + input_h) < H - 140):
        return base_layout

    result = {
        "sidebar_w": sidebar_w,
        "chat_start_x": chat_start_x,
        "header_h": header_h,
        "input_h": input_h,
        "total_w_px": W,
        "total_h_px": H,
    }

    # 仅在首次检测到显著校准偏移 (>15px) 时记录一次诊断日志，避免刷屏
    if calibrated_fields:
        shifted = (
            abs(chat_start_x - base_layout["chat_start_x"]) > 15
            or abs(input_h - base_layout["input_h"]) > 15
            or abs(header_h - base_layout["header_h"]) > 15
            or abs(sidebar_w - base_layout["sidebar_w"]) > 15
        )
        log_key = (W, H, sidebar_w, chat_start_x, header_h, input_h)
        if shifted and log_key != _LAST_CALIBRATED_LOG_KEY:
            vals = (sidebar_w, chat_start_x, header_h, input_h)
            prev = _LAST_CALIBRATED_VALUES
            # 分割线检测有 ±1px 抖动（如 83/84、383/384）：与上次实际打印值相近时不重复刷日志
            if not (
                prev is not None
                and _LAST_CALIBRATED_LOG_KEY is not None
                and (W, H) == (_LAST_CALIBRATED_LOG_KEY[0], _LAST_CALIBRATED_LOG_KEY[1])
                and all(abs(a - b) <= 2 for a, b in zip(vals, prev))
            ):
                _LAST_CALIBRATED_LOG_KEY = log_key
                _LAST_CALIBRATED_VALUES = vals
                log(
                    f"📐 [分割线自动校准] {W}x{H} -> "
                    f"sidebar_w={sidebar_w}, chat_start_x={chat_start_x}, "
                    f"header_h={header_h}, input_h={input_h} (命中: {','.join(calibrated_fields)})"
                )
    return result

def compute_wechat_layout(W, H, img=None):
    """
    基于微信 PC 客户端原生物理布局结构计算关键区域：
    - 默认按窗口比例计算基线布局（100% 向后兼容）；
    - 当传入窗口图像/数组 img 时，自动叠加上视觉分割线精准校准并在任意异常下无缝兜底回退。
    """
    sidebar_w = max(55, int(0.055 * W))
    chat_start_x = max(320, int(0.285 * W))
    header_h = max(85, int(0.110 * H))
    input_h = min(220, max(140, int(0.160 * H)))
    
    base_layout = {
        "sidebar_w": sidebar_w,
        "chat_start_x": chat_start_x,
        "header_h": header_h,
        "input_h": input_h,
        "total_w_px": W,
        "total_h_px": H
    }
    if img is None:
        return base_layout
    try:
        arr_rgb = img if isinstance(img, np.ndarray) else np.asarray(img)
        return detect_wechat_dividers(arr_rgb, base_layout)
    except Exception:
        return base_layout

def get_wechat_roi_boxes(layout):
    """基于当前 layout 生成顶栏、左侧会话列表、右侧聊天区三个精准 ROI 裁切框 (x1, y1, x2, y2)"""
    W = int(layout["total_w_px"])
    H = int(layout["total_h_px"])
    sidebar_w = int(layout["sidebar_w"])
    chat_start_x = int(layout["chat_start_x"])
    header_h = int(layout["header_h"])
    input_h = int(layout["input_h"])

    header_box = (
        # 顶栏标题只取聊天区内部：chat_start_x 左侧属于会话列表（时间戳会落在顶栏高度内）
        max(0, chat_start_x),
        0,
        min(W, chat_start_x + int(0.80 * (W - chat_start_x))),
        min(H, header_h + 15),
    )
    sidebar_box = (
        max(0, sidebar_w - 5),
        max(0, header_h - 5),
        min(W, chat_start_x + 5),
        min(H, max(header_h + 20, H - 10)),
    )
    chat_box = (
        max(0, chat_start_x + 5),
        max(0, header_h + 5),
        min(W, max(chat_start_x + 25, W - 5)),
        min(H, max(header_h + 30, H - int(input_h * 0.70) + 10)),
    )
    return {
        "header": header_box,
        "sidebar": sidebar_box,
        "chat": chat_box,
    }

def ocr_crop_roi(img, crop_box, max_w=None, engine=None):
    """
    局部 ROI 精准裁剪 OCR，并将识别框自动回投至整窗物理像素坐标系：
    - 宽度不超过 max_w（或 max_w=None）时保持 100% 原始分辨率识别，保留短词与语音时长细节；
    - 超宽时仅轻度等比缩放到 max_w，兼顾速度与精度。
    """
    if img is None or not crop_box:
        return []
    W, H = img.size
    x1 = max(0, min(W, int(crop_box[0])))
    y1 = max(0, min(H, int(crop_box[1])))
    x2 = max(0, min(W, int(crop_box[2])))
    y2 = max(0, min(H, int(crop_box[3])))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return []

    roi = img.crop((x1, y1, x2, y2))
    rw, rh = roi.size
    ratio = 1.0
    if max_w and rw > int(max_w):
        ratio = float(max_w) / float(rw)
        roi_in = roi.resize((int(max_w), max(1, int(rh * ratio))), Image.Resampling.BILINEAR)
    else:
        roi_in = roi

    res_raw = _ocr_engine_call(roi_in, engine)
    mapped = []
    for b, txt, sc in (res_raw or []):
        mapped_box = [[pt[0] / ratio + x1, pt[1] / ratio + y1] for pt in b]
        mapped.append((mapped_box, txt, sc))
    return mapped

# ---- OCR 稳健性参数（统一在此调）----
_OCR_MIN_CONFIDENCE = 0.55   # 低于此置信度的行视为噪声丢弃
_OCR_SHORT_TEXT_LEN = 2      # 长度 <= 此值视为短消息，做放大二次识别
_OCR_REOCR_SCALE = 3         # 短消息二次识别的放大倍数
_OCR_LINE_REFINE_SCALE = 2.0 # 中英文混排/低置信度整行二次识别放大倍数（恢复空格与重复字母）
_OCR_LINE_REFINE_MAX_W = 1400
_OCR_LINE_REFINE_MIN_CONF = 0.92  # 低于此置信度的行触发整行放大重识别
_HEADER_OCR_SCALE = 2.0      # 顶栏标题放大倍数（重复字更稳）
_HEADER_MAX_W = 1600         # 顶栏放大后宽度上限
_SIDEBAR_OCR_SCALE = 1.5     # 侧栏会话列表放大倍数（配合 PP-OCRv4 昵称识别更稳）
_SIDEBAR_MAX_W = 1400
# emoji 像素判定（彩色表情：高饱和彩色像素，区别于纯文字与气泡底色）
_EMOJI_MIN_PIXELS = 25
_EMOJI_CHROMA_MIN = 50
_EMOJI_LUM_MAX = 235
_EMOJI_MAX_SPAN = 64   # emoji 彩色像素集中范围；横跨上百像素的是图片/表情包缩略图，不算 emoji


def _is_paddle_vl_backend():
    return str(globals().get("_BACKEND_NAME") or "").strip().lower() in (
        "paddleocr_vl", "paddleocr-vl", "paddleocr_vl_1.8"
    )


def _ocr_engine_call(roi_in, engine=None):
    """统一 OCR 调用入口：固定 use_cls=False（聊天文字永远是水平的，跳过方向分类明显提速）。

    rapidocr_onnxruntime 1.2.3 只接受 str/ndarray/bytes/Path（直接传 PIL 会抛 LoadImageError），
    且返回的置信度是字符串；这里统一转成 RGB ndarray 并把结果规范为 (box, str, float)。
    """
    runner = engine if engine is not None else ocr_engine
    if runner is None:
        return []
    try:
        if getattr(runner, "_accepts_pil", False) or hasattr(runner, "__code__"):
            # PaddleOCR-VL worker 代理直接接受 PIL：避免 RGB ndarray 往返拷贝；
            # 单测/自定义 Python OCR 回调也按原约定直接接收 PIL ROI
            inp = roi_in
        else:
            inp = np.array(roi_in.convert("RGB")) if hasattr(roi_in, "convert") else roi_in
        try:
            res_raw, _ = runner(inp, use_cls=False)
        except TypeError:
            res_raw, _ = runner(inp)
    except Exception:
        # 部分外部传入的真实 RapidOCR 实例遇到 PIL 会抛 LoadImageError，转 ndarray 兜底重试一次
        if hasattr(roi_in, "convert"):
            try:
                arr_in = np.array(roi_in.convert("RGB"))
                try:
                    res_raw, _ = runner(arr_in, use_cls=False)
                except TypeError:
                    res_raw, _ = runner(arr_in)
            except Exception:
                return []
        else:
            return []
    out = []
    for item in (res_raw or []):
        try:
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                out.append((item[0], str(item[1]), float(item[2])))
        except Exception:
            continue
    return out


def reocr_box(img, box, scale=_OCR_REOCR_SCALE, engine=None):
    """对单个 OCR 框放大后二次识别（单字符/两字短消息召回更高）。

    返回 (text, confidence) 或 None。
    """
    if img is None or not box:
        return None
    # PaddleOCR-VL-1.8 单次识别精度足够，跳过针对小模型短文本的二次放大重识别，避免每次多耗数秒
    if engine is None and _is_paddle_vl_backend():
        return None
    W, H = img.size
    xs = [float(pt[0]) for pt in box]
    ys = [float(pt[1]) for pt in box]
    pad_x, pad_y = 6, 6
    x1 = max(0, int(min(xs)) - pad_x)
    y1 = max(0, int(min(ys)) - pad_y)
    x2 = min(W, int(max(xs)) + pad_x)
    y2 = min(H, int(max(ys)) + pad_y)
    if x2 - x1 < 4 or y2 - y1 < 4:
        return None
    roi = img.crop((x1, y1, x2, y2))
    roi = roi.resize((roi.width * scale, roi.height * scale), Image.Resampling.LANCZOS)
    best = None
    # 小图/短行放大后仍很小，用宽 ROI 引擎避免 min 策略再强行放大到 736px 短边
    runner = engine if engine is not None else ocr_engine_wide
    for item in _ocr_engine_call(roi, runner):
        try:
            txt = str(item[1]).strip()
            sc = float(item[2])
        except Exception:
            continue
        if not txt:
            continue
        if best is None or len(txt) > len(best[0]) or (len(txt) == len(best[0]) and sc > best[1]):
            best = (txt, sc)
    return best


_CJK_CHAR_RE = re.compile(r'[\u4e00-\u9fff]')
_ASCII_ALNUM_RE = re.compile(r'[A-Za-z0-9]')
_ASCII_LETTER_RE = re.compile(r'[A-Za-z]')
_REPEAT_ALNUM_RE = re.compile(r'([A-Za-z0-9])\1\1')
# 中英文之间完全没有空格/标点分隔（如 "Hello世界"）：VLM 整窗识别最易丢失的空格形态
_CJK_ASCII_ADJ_RE = re.compile(r'(?:[\u4e00-\u9fff][A-Za-z]|[A-Za-z][\u4e00-\u9fff])')


def _normalize_ocr_text(text):
    """OCR 文本轻量规范化：中文语境下半角标点归全角、全角标点后不留空格、压缩多余空格。

    不改变英文单词之间/中英文之间的单个空格，用于保留「English words」「数字 12345」等真实空格。
    """
    if text is None:
        return ""
    s = str(text).strip()
    if not s:
        return ""
    if _CJK_CHAR_RE.search(s):
        # 中文后面的半角问号/叹号/冒号/分号是 OCR 常见误判，统一回全角
        s = re.sub(r'(?<=[\u4e00-\u9fff])\?', '？', s)
        s = re.sub(r'(?<=[\u4e00-\u9fff])!', '！', s)
        s = re.sub(r'(?<=[\u4e00-\u9fff])\s*:\s*', '：', s)
        s = re.sub(r'(?<=[\u4e00-\u9fff])\s*;\s*', '；', s)
        # 全角标点后不留空格
        s = re.sub(r'([，。！？；：、])\s+', r'\1', s)
    s = re.sub(r' {2,}', ' ', s).strip()
    return s


def _smart_join_lines(a, b):
    """智能拼接气泡内的换行/拆框文本：中文直接相连，ASCII 字母数字边界补一个空格。

    - 「会不会」+「被截断」→「会不会被截断」（不再插入假冒逗号）
    - 「数字」+「12345。」→「数字 12345。」
    - 「English」+「words」→「English words」
    """
    left = str(a or '').rstrip()
    right = str(b or '').lstrip()
    if not left:
        return right
    if not right:
        return left
    last, first = left[-1], right[0]
    left_ascii = last.isascii() and last.isalnum()
    right_ascii = first.isascii() and first.isalnum()
    if left_ascii or right_ascii:
        return left + ' ' + right
    return left + right


def _join_positioned_text(items, row_tol=10.0):
    """把 [(cy, cx, text), ...] 按行分组：同一行内按 x 拼接，行与行之间智能拼接。"""
    if not items:
        return ""
    items = sorted(items, key=lambda t: (t[0], t[1]))
    rows = []
    for cy, cx, txt in items:
        txt = str(txt or '').strip()
        if not txt:
            continue
        if rows and abs(cy - rows[-1][0]) <= row_tol:
            rows[-1][1].append((cx, txt))
        else:
            rows.append([cy, [(cx, txt)]])
    text = ""
    for _cy, frags in rows:
        frags.sort(key=lambda t: t[0])
        row_text = ""
        for _cx, t in frags:
            row_text = _smart_join_lines(row_text, t)
        text = _smart_join_lines(text, row_text)
    return text


def _reocr_line(img, box, scale=_OCR_LINE_REFINE_SCALE, engine=None):
    """对单行 OCR 框放大 2x 重识别（宽 ROI 引擎），返回 (规范化文本, 置信度) 或 None。

    整行 2x 放大能把 1x 漏掉的重复字母（Htti00 → Httti00）与英文单词间空格
    （Englishwords → English words）稳定还原。
    """
    if img is None or not box:
        return None
    W, H = img.size
    xs = [float(pt[0]) for pt in box]
    ys = [float(pt[1]) for pt in box]
    x1 = max(0, int(min(xs)) - 6)
    y1 = max(0, int(min(ys)) - 5)
    x2 = min(W, int(max(xs)) + 6)
    y2 = min(H, int(max(ys)) + 5)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    roi = img.crop((x1, y1, x2, y2))
    ratio = float(scale)
    if roi.width * ratio > _OCR_LINE_REFINE_MAX_W:
        ratio = _OCR_LINE_REFINE_MAX_W / float(roi.width)
    if ratio > 1.0:
        roi = roi.resize(
            (max(1, int(roi.width * ratio)), max(1, int(roi.height * ratio))),
            Image.Resampling.LANCZOS,
        )
    runner = engine if engine is not None else ocr_engine_wide
    items = []
    for item in _ocr_engine_call(roi, runner):
        try:
            bb, txt, sc = item[0], str(item[1]).strip(), float(item[2])
        except Exception:
            continue
        if not txt or sc < _OCR_MIN_CONFIDENCE:
            continue
        cy = (bb[0][1] + bb[2][1]) / 2.0
        cx = bb[0][0]
        items.append((cy, cx, txt, sc))
    if not items:
        return None
    row_tol = max(8.0, 10.0 * ratio)
    grouped = _join_positioned_text([(cy, cx, txt) for cy, cx, txt, _sc in items], row_tol=row_tol)
    text = _normalize_ocr_text(grouped)
    if not text:
        return None
    conf = max(sc for _cy, _cx, _txt, sc in items)
    return text, conf


def _needs_ocr_line_refine(text, conf):
    """判断某行是否值得做 2x 放大重识别：低置信度 / 中英文混排 / ASCII 三连重复字符。"""
    if not text:
        return False
    try:
        if float(conf) < _OCR_LINE_REFINE_MIN_CONF:
            return True
    except Exception:
        pass
    if _CJK_CHAR_RE.search(text) and _ASCII_LETTER_RE.search(text):
        # PaddleOCR-VL-1.8：已带合理空格/标点分隔的中英混排整窗识别本就准确，
        # 仅对「中英文紧贴」这种易丢空格的形态做 2x 整行重识别，省掉每次 ~1.3s 的无效 VLM 调用
        if _is_paddle_vl_backend():
            return bool(_CJK_ASCII_ADJ_RE.search(text))
        return True
    if _REPEAT_ALNUM_RE.search(text):
        return True
    return False


def _preprocess_sidebar_highlight(roi_img):
    """把侧栏“当前选中会话”的绿底浅字行反转为白底黑字。

    选中行是深绿底 + 浅色文字（对比度低且带抗锯齿混色），OCR 会把
    「帅帅帅帅帅啊」认成「帅师师师帅帅啊」之类的乱码；按亮度线性映射成
    黑字白底后识别准确率明显提升。非选中行保持原样。
    """
    try:
        arr = np.array(roi_img.convert("RGB"))
        h, w = arr.shape[:2]
        if w < 60 or h < 60:
            return roi_img
        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)
        green = (g > r + 18) & (g > b + 18) & (g > 45)
        if int(green.sum()) < 200:
            return roi_img
        wide_rows = np.where(green.sum(axis=1) >= int(w * 0.30))[0]
        if wide_rows.size == 0:
            return roi_img
        # 取最长的连续高亮带（允许 6px 内的断裂，抗文字笔画干扰）
        runs = []
        start = prev = int(wide_rows[0])
        for y in wide_rows[1:]:
            y = int(y)
            if y - prev <= 6:
                prev = y
            else:
                runs.append((start, prev))
                start = prev = y
        runs.append((start, prev))
        y1, y2 = max(runs, key=lambda run: run[1] - run[0])
        if y2 - y1 < 20:
            return roi_img
        band = np.zeros((h, w), dtype=bool)
        band[y1:y2 + 1, :] = True
        bg_mask = green & band
        if int(bg_mask.sum()) < 100:
            return roi_img
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        bg_lum = float(np.median(lum[bg_mask]))
        hi_lum = float(np.percentile(lum[band], 99.5))
        if hi_lum <= bg_lum + 20:
            return roi_img
        t = np.clip((lum - bg_lum) / (hi_lum - bg_lum), 0.0, 1.0)
        gray = (255.0 * (1.0 - t)).astype(np.uint8)
        out = arr.copy()
        x_cut = int(w * 0.20)  # 左侧 20% 是头像区，保持原样
        region = band.copy()
        region[:, :x_cut] = False
        for c in range(3):
            ch = out[:, :, c]
            ch[region] = gray[region]
        return Image.fromarray(out)
    except Exception:
        return roi_img


def ocr_header(img, layout, engine=None):
    """顶栏标题 OCR：2x LANCZOS 放大 + 宽 ROI 引擎。

    1x 原图对「帅帅帅帅帅啊」这类重复汉字会漏字（只认成「帅帅帅帅啊」），
    2x 放大后识别稳定正确；宽 ROI 引擎避免小图被再次强行放大。
    """
    if img is None or not layout:
        return []
    box = get_wechat_roi_boxes(layout).get("header")
    if not box:
        return []
    W, H = img.size
    x1 = max(0, min(W, int(box[0])))
    y1 = max(0, min(H, int(box[1])))
    x2 = max(0, min(W, int(box[2])))
    y2 = max(0, min(H, int(box[3])))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return []
    roi = img.crop((x1, y1, x2, y2))
    ratio = _HEADER_OCR_SCALE
    if roi.width * ratio > _HEADER_MAX_W:
        ratio = _HEADER_MAX_W / float(roi.width)
    if ratio > 1.0:
        roi_in = roi.resize(
            (max(1, int(roi.width * ratio)), max(1, int(roi.height * ratio))),
            Image.Resampling.LANCZOS,
        )
    else:
        ratio = 1.0
        roi_in = roi
    runner = engine if engine is not None else ocr_engine_wide
    mapped = []
    for b, txt, sc in _ocr_engine_call(roi_in, runner):
        mapped_box = [[pt[0] / ratio + x1, pt[1] / ratio + y1] for pt in b]
        mapped.append((mapped_box, txt, sc))
    return mapped


def ocr_sidebar(img, layout, engine=None):
    """侧栏会话列表 OCR：选中行绿底白字预处理 + 2x 放大 + 宽 ROI 引擎。"""
    if img is None or not layout:
        return []
    box = get_wechat_roi_boxes(layout).get("sidebar")
    if not box:
        return []
    W, H = img.size
    x1 = max(0, min(W, int(box[0])))
    y1 = max(0, min(H, int(box[1])))
    x2 = max(0, min(W, int(box[2])))
    y2 = max(0, min(H, int(box[3])))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return []
    roi = _preprocess_sidebar_highlight(img.crop((x1, y1, x2, y2)))
    ratio = _SIDEBAR_OCR_SCALE
    if roi.width * ratio > _SIDEBAR_MAX_W:
        ratio = _SIDEBAR_MAX_W / float(roi.width)
    if ratio > 1.0:
        roi_in = roi.resize(
            (max(1, int(roi.width * ratio)), max(1, int(roi.height * ratio))),
            Image.Resampling.LANCZOS,
        )
    else:
        ratio = 1.0
        roi_in = roi
    runner = engine if engine is not None else ocr_engine_wide
    mapped = []
    for b, txt, sc in _ocr_engine_call(roi_in, runner):
        mapped_box = [[pt[0] / ratio + x1, pt[1] / ratio + y1] for pt in b]
        mapped.append((mapped_box, txt, sc))
    return mapped

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, ctypes.c_ssize_t)
user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.c_ssize_t]
user32.EnumWindows.restype = wintypes.BOOL

_WECHAT_PROC_NAMES = {"wechat.exe", "weixin.exe"}

def _get_hwnd_process_name(hwnd):
    """通过 Win32 原生 API 获取窗口所属进程文件名（小写），失败返回空串"""
    h_proc = None
    try:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h_proc = kernel32.OpenProcess(0x1000, False, pid.value)
        if not h_proc:
            return ""
        buf_len = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(buf_len)):
            return os.path.basename(buf.value).lower()
    except Exception:
        pass
    finally:
        if h_proc:
            try:
                kernel32.CloseHandle(h_proc)
            except Exception:
                pass
    return ""

class WINDOWPLACEMENT(ctypes.Structure):
    """Win32 WINDOWPLACEMENT 结构体 (用于读取窗口正常放置位置与尺寸)。"""
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT),
    ]


def _get_window_effective_size(hwnd):
    """获取窗口有效尺寸：最小化时 GetWindowRect 只返回 157x25 占位矩形，回退到正常放置尺寸。"""
    try:
        rect = wintypes.RECT()
        has_rect = bool(user32.GetWindowRect(hwnd, ctypes.byref(rect)))
        w_px = (rect.right - rect.left) if has_rect else 0
        h_px = (rect.bottom - rect.top) if has_rect else 0
    except Exception:
        w_px = h_px = 0
    try:
        if user32.IsIconic(hwnd):
            wp = WINDOWPLACEMENT()
            wp.length = ctypes.sizeof(WINDOWPLACEMENT)
            if user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
                r = wp.rcNormalPosition
                nw = r.right - r.left
                nh = r.bottom - r.top
                if nw > 0 and nh > 0:
                    return int(nw), int(nh)
    except Exception:
        pass
    return int(w_px), int(h_px)


def get_wechat_hwnd():
    ensure_default_desktop()
    candidates = []
    def enum_proc(hwnd, lp):
        class_buff = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buff, 256)
        c = class_buff.value
        is_wx_v4 = "Qt51514QWindowIcon" in c
        is_wx_v3 = "WeChatMainWndForPC" in c
        if is_wx_v4 or is_wx_v3:
            # 校验进程镜像名，防止误抓其他 Qt5.15.14 第三方软件窗口
            proc_name = _get_hwnd_process_name(hwnd)
            if proc_name and proc_name not in _WECHAT_PROC_NAMES:
                return True
            if not proc_name and not is_wx_v3:
                return True

            wname = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, wname, 256)
            t = wname.value
            w_px, h_px = _get_window_effective_size(hwnd)
            area = max(0, w_px) * max(0, h_px)
            is_vis = bool(user32.IsWindowVisible(hwnd))
            is_iconic = bool(user32.IsIconic(hwnd))

            # 微信 4.0 空壳代理窗口：标题固定为 "Weixin" 且不可见或尺寸极小（避免误藏英文版微信真实大主窗）
            is_shell = (t == "Weixin" and (not is_vis or w_px < 300 or h_px < 200))
            ver = 4 if is_wx_v4 else 3
            if is_shell:
                try:
                    user32.ShowWindow(hwnd, 0) # SW_HIDE 静默隐藏空壳代理窗口
                except Exception:
                    pass
                return True

            # 过滤极小的子浮窗/工具条（保留最小化或离屏主窗）
            if w_px >= 300 and h_px >= 200:
                # 优先选标题为 "微信"/"WeChat"/"Weixin" 且面积最大的可见窗口
                is_main_title = t in ("微信", "WeChat", "Weixin")
                candidates.append((is_main_title, is_vis, not is_iconic, area, hwnd, ver))
        return True
        
    cb = WNDENUMPROC(enum_proc)
    user32.EnumWindows(cb, 0)
    
    if candidates:
        candidates.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
        return candidates[0][4], candidates[0][5]
    return None, None

def grab_wechat_window(hwnd):
    """
    开发版后台静默离屏抓图引擎（PrintWindow / DWM）：
    无论微信被其他窗口覆盖压在底层还是处于离屏隐形状态，都能静默抓取微信自身的 100% 真实画面！
    """
    try:
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w <= 0 or h <= 0:
            w, h = 1100, 750
            
        scale = get_window_dpi_scale(hwnd)
        
        hwnd_dc = None
        mfc_dc = None
        save_bitmap = None
        old_bitmap = None
        img = None
        try:
            hwnd_dc = user32.GetWindowDC(hwnd)
            mfc_dc = gdi32.CreateCompatibleDC(hwnd_dc)
            save_bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
            old_bitmap = gdi32.SelectObject(mfc_dc, save_bitmap)
            
            result = user32.PrintWindow(hwnd, mfc_dc, 2)
            if not result:
                result = user32.PrintWindow(hwnd, mfc_dc, 0)
                
            if result:
                class BITMAPINFOHEADER(ctypes.Structure):
                    _fields_ = [
                        ('biSize', wintypes.DWORD),
                        ('biWidth', wintypes.LONG),
                        ('biHeight', wintypes.LONG),
                        ('biPlanes', wintypes.WORD),
                        ('biBitCount', wintypes.WORD),
                        ('biCompression', wintypes.DWORD),
                        ('biSizeImage', wintypes.DWORD),
                        ('biXPelsPerMeter', wintypes.LONG),
                        ('biYPelsPerMeter', wintypes.LONG),
                        ('biClrUsed', wintypes.DWORD),
                        ('biClrImportant', wintypes.DWORD)
                    ]
                bmi = BITMAPINFOHEADER()
                bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
                bmi.biWidth = w
                bmi.biHeight = -h # top-down
                bmi.biPlanes = 1
                bmi.biBitCount = 32
                bmi.biCompression = 0
                
                buf = ctypes.create_string_buffer(w * h * 4)
                gdi32.GetDIBits(mfc_dc, save_bitmap, 0, h, buf, ctypes.byref(bmi), 0)
                img = Image.frombuffer('RGBA', (w, h), buf, 'raw', 'BGRA', 0, 1).convert('RGB')
        finally:
            if old_bitmap and mfc_dc:
                gdi32.SelectObject(mfc_dc, old_bitmap)
            if save_bitmap:
                gdi32.DeleteObject(save_bitmap)
            if mfc_dc:
                gdi32.DeleteDC(mfc_dc)
            if hwnd_dc:
                user32.ReleaseDC(hwnd, hwnd_dc)
        
        if img and np.array(img).max() > 10:
            return img, rect, scale
        else:
            # 备用：物理截屏（按虚拟桌面多屏边界判断，支持左/上副屏；进程已 Per-Monitor DPI Aware，直接使用物理坐标不再重乘 scale）
            vx = user32.GetSystemMetrics(76)
            vy = user32.GetSystemMetrics(77)
            vw = user32.GetSystemMetrics(78) or 1920
            vh = user32.GetSystemMetrics(79) or 1080
            in_virtual_screen = (
                rect.right > vx and rect.left < (vx + vw)
                and rect.bottom > vy and rect.top < (vy + vh)
            )
            if in_virtual_screen:
                bbox = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
                fallback_img = ImageGrab.grab(bbox=bbox, all_screens=True).convert('RGB')
                return fallback_img, rect, scale
            return img, rect, scale
    except Exception:
        return None, None, 1.0

def activate_wechat(hwnd):
    """
    Win32 穿透提权引擎：
    突破 Windows 10/11 防抢焦点 (ASFW) 与输入队列隔离，赋予微信合法键盘输入权限。
    """
    try:
        ensure_default_desktop()
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9) # SW_RESTORE
            time.sleep(0.04)
        elif not user32.IsWindowVisible(hwnd):
            # 收进托盘/被隐藏时 IsIconic 为假，必须显式 Show 才能成为前台窗口
            user32.ShowWindow(hwnd, 5) # SW_SHOW
            time.sleep(0.04)
            
        cur_fore = user32.GetForegroundWindow()
        cur_thread = user32.GetWindowThreadProcessId(cur_fore, None) if cur_fore else 0
        wx_thread = user32.GetWindowThreadProcessId(hwnd, None)
        my_thread = kernel32.GetCurrentThreadId()
        
        attached_cur = False
        attached_my = False
        try:
            if cur_thread and cur_thread != wx_thread:
                attached_cur = bool(user32.AttachThreadInput(cur_thread, wx_thread, True))
            if my_thread and my_thread != wx_thread:
                attached_my = bool(user32.AttachThreadInput(my_thread, wx_thread, True))
                
            # 瞬时穿透提升 Z-Order 并切换焦点 (SWP_NOSIZE | SWP_NOMOVE = 0x0003)
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0003 | 0x0040)
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            user32.SwitchToThisWindow(hwnd, True)
            user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0003)
        finally:
            if attached_cur:
                user32.AttachThreadInput(cur_thread, wx_thread, False)
            if attached_my:
                user32.AttachThreadInput(my_thread, wx_thread, False)
                
        time.sleep(0.03)
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False

def desktop_interactive():
    """桌面是否有可交互前台窗口（锁屏 / 安全桌面 / 会话断开时为 False）。

    锁屏后普通进程既没有前台窗口、也不允许设前台，前台提权通道必然失败；
    提前判掉可以省掉每次发送几十秒的重试（实测一次发送在锁屏时空转 30s+）。
    """
    try:
        return bool(user32.GetForegroundWindow())
    except Exception:
        return True


def restore_user_foreground(orig_hwnd, wx_hwnd):
    """把前台焦点还给用户原窗口：先走普通方式，失败后用线程输入附加兜底，并短重试。
    不移动、不缩放任何窗口；还原失败时写一条日志，方便定位。"""
    if not orig_hwnd or orig_hwnd == wx_hwnd:
        return True
    try:
        if not user32.IsWindow(orig_hwnd):
            return False
        my_thread = kernel32.GetCurrentThreadId()
        for _ in range(3):
            if user32.GetForegroundWindow() == orig_hwnd:
                return True
            user32.SetForegroundWindow(orig_hwnd)          # ① 原来的普通做法
            time.sleep(0.02)
            if user32.GetForegroundWindow() == orig_hwnd:
                return True
            fg = user32.GetForegroundWindow()              # ② 被 Windows 拒绝时才兜底
            fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
            attached = False
            try:
                if fg_thread and fg_thread != my_thread:
                    attached = bool(user32.AttachThreadInput(my_thread, fg_thread, True))
                user32.SetForegroundWindow(orig_hwnd)
                user32.BringWindowToTop(orig_hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(my_thread, fg_thread, False)
            time.sleep(0.03)
            if user32.GetForegroundWindow() == orig_hwnd:
                return True
        log("⚠️ [焦点还原失败] 未能把键盘焦点还给原窗口，请点一下你正在用的窗口再继续打字")
        return False
    except Exception:
        return False

def _send_msg_sync(hwnd, msg, wparam, lparam, timeout_ms=200):
    """同步投递任意窗口消息（SendMessageTimeout）：返回时目标线程已处理完该消息。"""
    try:
        out = ctypes.c_size_t(0)
        SMTO_ABORTIFHUNG = 0x0002
        rc = user32.SendMessageTimeoutW(
            hwnd, int(msg), int(wparam), int(lparam),
            SMTO_ABORTIFHUNG, int(timeout_ms), ctypes.byref(out),
        )
        return bool(rc)
    except Exception:
        return False


def post_click_client_point(hwnd, client_x, client_y):
    """向微信窗口投递局部点击消息，绝对不调用 SetCursorPos，物理鼠标 1 个像素都不会动！

    2026-12-20 加固：改用同步 SendMessageTimeout 投递 WM_MOUSEMOVE/LBUTTONDOWN/
    LBUTTONUP（原来全是 PostMessage 异步排队，后续同步按键可能抢在点击之前被处理，
    导致输入框还没聚焦、粘贴没生效）。同步超时/失败时降级回 PostMessage 不丢点击。
    """
    try:
        lParam = (int(client_y) << 16) | (int(client_x) & 0xFFFF)
        _send_msg_sync(hwnd, 0x0200, 0x0000, lParam, timeout_ms=200)  # WM_MOUSEMOVE
        time.sleep(0.01)
        if not _send_msg_sync(hwnd, 0x0201, 0x0001, lParam, timeout_ms=200):  # WM_LBUTTONDOWN
            user32.PostMessageW(hwnd, 0x0201, 0x0001, lParam)
            time.sleep(0.02)
        if not _send_msg_sync(hwnd, 0x0202, 0x0000, lParam, timeout_ms=200):  # WM_LBUTTONUP
            user32.PostMessageW(hwnd, 0x0202, 0x0000, lParam)
        time.sleep(0.03)
    except Exception:
        pass

def _post_key_message(hwnd, vk, hold=0.025, settle=0.02):
    """向指定窗口投递一次按键，不进入物理键盘队列、不依赖前台焦点。

    使用 SendMessageTimeout 同步投递（而非 PostMessage 异步排队）：返回时目标线程
    已处理完该按键，避免 Enter/退格与后续恢复焦点、下一轮粘贴发生竞态（Enter 延迟
    处理会导致验收误判残留、触发重发风险）。
    """
    try:
        scan = user32.MapVirtualKeyW(int(vk), 0) & 0xFF
        down_lp = 1 | (scan << 16)
        up_lp = down_lp | (1 << 30) | (1 << 31)
        ok_down = _send_key_sync(hwnd, 0x0100, int(vk), down_lp)
        time.sleep(hold)
        ok_up = _send_key_sync(hwnd, 0x0101, int(vk), up_lp)
        if settle > 0:
            time.sleep(settle)
        return ok_down and ok_up
    except Exception:
        return False


def clear_input_box_background(hwnd, layout=None, max_backspaces=30):
    """后台清空输入框残留文字，并带「确认为空」验证。

    2026-12-20 加固：旧版只发 Ctrl+A + Backspace 且不验证——而 Ctrl+A 本身也会丢修饰键
    （丢 Ctrl 时变成键入字面量 a，Backspace 只删掉这个 a，残留原封不动），后续粘贴叠加
    在残留上，曾造成「一 视频吗」发成「一 视频吗dii」的真实误发。

    新流程：Ctrl+A + Backspace 快路径 → 抓图验证；验证不了或仍有墨迹时，追加
    无修饰键的纯 Backspace 循环（Backspace 与 Enter 同类，实测从不丢），逐字符清残
    并每轮 OCR 验证，直到确认输入框为空。返回 True = 已确认清空。
    layout=None 时退化为旧行为（只投递不验证）。"""
    try:
        if not _post_ctrl_key_message(hwnd, 0x41, hold=0.03, settle=0.10):  # Ctrl+A
            if layout is None:
                return False
        else:
            _post_key_message(hwnd, 0x08, hold=0.02, settle=0.05)  # Backspace
        if layout is None:
            return True
        for _ in range(max_backspaces):
            img, _, _ = grab_wechat_window(hwnd)
            if img and _input_box_is_empty(img, layout) is True:
                return True
            if img and not input_box_has_text(img, layout):
                # 只剩图片预览等非文字残留：纯 Backspace 文字循环清不掉，交给 clear_input_box_images
                return False
            _post_key_message(hwnd, 0x08, hold=0.01, settle=0.02)  # 无修饰键 Backspace
        img, _, _ = grab_wechat_window(hwnd)
        return bool(img and _input_box_is_empty(img, layout) is True)
    except Exception:
        return False


def clear_input_box_foreground(hwnd=None, layout=None, max_backspaces=30):
    """前台清空输入框残留文字（真实 Ctrl+A → Backspace），带验证与失焦保护。

    2026-12-22 加固：旧版只发键不验证、无条件返回 True——前台清空失败后继续粘贴
    会叠出「旧残留 + 新消息」。现在传入 hwnd/layout 时：光标先落右侧，Ctrl+A+Backspace
    后抓图用 `_input_box_is_empty` 复验；仍非空则补无修饰键 Backspace 逐字符清，
    每次按键前确认微信仍是前台窗口（防串窗），确认清空才返回 True。
    hwnd/layout 缺省时退化为旧版行为（只投递不验证）。
    """
    try:
        if hwnd is not None and layout is not None:
            img0, _, _ = grab_wechat_window(hwnd)
            if img0 is None:
                return False
            W, H = img0.size
            post_click_client_point(hwnd, int(W - 140), int(H - 100))
            time.sleep(0.04)
            if user32.GetForegroundWindow() != hwnd:
                return False
        user32.keybd_event(0x11, 0, 0, 0)
        user32.keybd_event(0x41, 0, 0, 0)
        time.sleep(0.01)
        user32.keybd_event(0x41, 0, 0x0002, 0)
        user32.keybd_event(0x11, 0, 0x0002, 0)
        time.sleep(0.02)
        user32.keybd_event(0x08, 0, 0, 0)
        time.sleep(0.01)
        user32.keybd_event(0x08, 0, 0x0002, 0)
        time.sleep(0.04)
        if hwnd is None or layout is None:
            return True
        img, _, _ = grab_wechat_window(hwnd)
        if img is None:
            return False
        if _input_box_is_empty(img, layout) is True:
            return True
        for _ in range(max_backspaces):
            if user32.GetForegroundWindow() != hwnd:
                return False
            user32.keybd_event(0x08, 0, 0, 0)
            time.sleep(0.01)
            user32.keybd_event(0x08, 0, 0x0002, 0)
            time.sleep(0.03)
            img, _, _ = grab_wechat_window(hwnd)
            if img is None:
                return False
            if _input_box_is_empty(img, layout) is True:
                return True
        img, _, _ = grab_wechat_window(hwnd)
        return bool(img is not None and _input_box_is_empty(img, layout) is True)
    except Exception:
        return False

def _send_key_sync(hwnd, msg, vk, lparam, timeout_ms=2000):
    """同步投递键消息：SendMessageTimeout 返回时目标线程已处理完该消息，
    保证微信 Qt 读取键盘状态时 Ctrl 仍处于按下态（PostMessage 异步处理会丢修饰键）。

    2026-12-20 修复：超时 400ms → 2000ms。原 400ms 下微信 UI 线程偶发繁忙（渲染/OCR 峰值）
    时超时返回，但消息仍会稍后送达——此时本线程已在 finally 里还原键盘状态（Ctrl 已抬起），
    消息到达时修饰键已丢，落框成字面量 v（日志高频故障「输入框只剩单个字符 v/m」的直接根因）。
    加长等待消除该竞态；SMTO_ABORTIFHUNG 保证线程真挂死时立即返回不阻塞。"""
    try:
        out = ctypes.c_size_t(0)
        SMTO_ABORTIFHUNG = 0x0002
        rc = user32.SendMessageTimeoutW(
            hwnd, int(msg), int(vk), int(lparam),
            SMTO_ABORTIFHUNG, int(timeout_ms), ctypes.byref(out),
        )
        return bool(rc)
    except Exception:
        return False

def _post_ctrl_key_message(hwnd, vk, hold=0.04, settle=0.16):
    """后台投递 Ctrl+<vk>：不激活微信、不调用 keybd_event / 物理键盘。

    短暂把本线程附加到微信 UI 线程的输入队列并在该队列里设置 Ctrl 按下状态，
    再**同步**向微信窗口投递键消息（SendMessageTimeout，处理完才返回）。

    2026-12-20 再加固：除线程键盘表外，另显式投递 VK_CONTROL 的 WM_KEYDOWN/UP
    （真实 Ctrl 键消息）。实测仅 SetKeyboardState 时仍偶发把 Ctrl+V 当字面量 v
    键入（Qt 的修饰键判定有自身键事件状态路径，不只看键盘表）；两条路径都喂到，
    并在 send_reply_instant 里加了内容不符时的后台清空重试，不再直接切前台。
    随后立即还原键盘状态并解绑，用户前台窗口和物理键盘全程不受影响。
    """
    wx_thread = 0
    my_thread = 0
    attached = False
    state_saved = False
    old_state = (ctypes.c_ubyte * 256)()
    new_state = (ctypes.c_ubyte * 256)()
    try:
        wx_thread = user32.GetWindowThreadProcessId(hwnd, None)
        my_thread = kernel32.GetCurrentThreadId()
        if not wx_thread:
            return False
        if wx_thread != my_thread:
            attached = bool(user32.AttachThreadInput(my_thread, wx_thread, True))
            if not attached:
                return False
        if not user32.GetKeyboardState(old_state):
            return False
        state_saved = True
        ctypes.memmove(new_state, old_state, 256)
        new_state[0x11] = 0x80  # VK_CONTROL
        new_state[0xA2] = 0x80  # VK_LCONTROL
        if not user32.SetKeyboardState(new_state):
            return False
        scan = user32.MapVirtualKeyW(int(vk), 0) & 0xFF
        down_lp = 1 | (scan << 16)
        up_lp = down_lp | (1 << 30) | (1 << 31)
        # 显式 Ctrl 键消息（VK_CONTROL）：覆盖只看自身键事件状态的 Qt 修饰键判定
        scan_ctrl = user32.MapVirtualKeyW(0x11, 0) & 0xFF
        c_down_lp = 1 | (scan_ctrl << 16)
        c_up_lp = c_down_lp | (1 << 30) | (1 << 31)
        _send_key_sync(hwnd, 0x0100, 0x11, c_down_lp)
        time.sleep(0.015)
        ok_down = _send_key_sync(hwnd, 0x0100, int(vk), down_lp)
        time.sleep(hold)
        ok_up = _send_key_sync(hwnd, 0x0101, int(vk), up_lp)
        time.sleep(0.015)
        _send_key_sync(hwnd, 0x0101, 0x11, c_up_lp)
        if settle > 0:
            time.sleep(settle)
        return ok_down and ok_up
    except Exception:
        return False
    finally:
        if state_saved:
            try:
                user32.SetKeyboardState(old_state)
            except Exception:
                pass
        if attached and wx_thread:
            try:
                user32.AttachThreadInput(my_thread, wx_thread, False)
            except Exception:
                pass


def _inject_text_wmchar(hwnd, text, timeout_ms=2000):
    """后台逐字符 WM_CHAR 注入纯文字：不依赖剪贴板、不依赖 Ctrl 修饰键。

    WM_CHAR 直接携带 UTF-16 码元，Qt 的键映射器（QWindowsKeyMapper.handleWM_CHAR）
    收到后直接向焦点控件插入文本——中文按单码元投递、emoji 代理对由 Qt 自行缓冲配对，
    从机制上绕开了「Ctrl+V 丢修饰键只键入字面量 v」整类故障，也不占用/污染系统剪贴板。
    同步 SendMessageTimeout 保证字符顺序与处理完成。
    仅适用于无换行的单行文本（换行必须走剪贴板 Ctrl+V，键入换行会被微信当作发送）。
    注入是否落框交给调用方的 staged_ok / input_box_content_ok 核对，不符即换通道兜底。
    """
    try:
        s = str(text)
        if not s or "\n" in s or "\r" in s:
            return False
        for ch in s:
            if not _send_key_sync(hwnd, 0x0102, ord(ch), 1, timeout_ms=timeout_ms):  # WM_CHAR
                return False
            time.sleep(0.004)
        return True
    except Exception:
        return False

# =============================================================================
# 4. HIGH-PERFORMANCE ROBUST NAME MATCHING & RED BADGE FILTER
# =============================================================================
def normalize_for_match(text):
    if not text:
        return ""
    t = str(text).lower().strip()
    t = re.sub(r'\s+', '', t)
    t = t.replace('0', 'o').replace('1', 'l').replace('i', 'l')
    t_clean = re.sub(r'[\^_\~\-\.\,\'\"\`\*\#\@\!\:\;\|\/\\]', '', t)
    return t_clean

def _header_ocr_tolerant_match(title, whitelist):
    """顶栏标题 OCR 容错：白名单仅一个联系人且为长昵称时，允许 OCR 误识 1 个汉字。

    仅在顶栏纯标题（无消息预览，调用前已过滤群聊/黑名单）且长度 >= 4 时放行：
      - 等长且恰好 1 个位置不同（形近误识，如「帅」→「师」）；
      - 多识/漏识 1~2 个字：目标名是识别结果的连续子串（如「帅帅帅帅帅啊阿」），
        或删掉目标名 1 个字后与识别结果相等（如「帅帅帅帅啊」漏了一个「帅」）。
    避免重复字昵称（如「帅帅帅帅帅啊」）因 OCR 多字/漏字导致发送前核验误判「非目标」而拒绝回发。
    """
    if not title or not whitelist or len(whitelist) != 1:
        return False
    t = normalize_for_match(title)
    w = normalize_for_match(str(whitelist[0] or ""))
    if not t or not w or len(w) < 4 or t == w:
        return False
    if len(t) == len(w):
        diff = [(a, b) for a, b in zip(t, w) if a != b]
        if len(diff) == 1:
            a, b = diff[0]
            return bool(_CJK_CHAR_RE.match(a) and _CJK_CHAR_RE.match(b))
        return False
    # 多识 1~2 个字：目标名完整出现在识别结果中
    if len(t) > len(w) and len(t) - len(w) <= 2 and w in t:
        return True
    # 漏识 1 个字：目标名删掉 1 个字后等于识别结果
    if len(w) - len(t) == 1:
        for i in range(len(w)):
            if w[:i] + w[i + 1:] == t:
                return True
    return False


def _header_title_matches(title, whitelist):
    """顶栏标题匹配：先走严格匹配，长昵称单联系人时允许 OCR 容错。返回 (是否命中, 命中目标)。"""
    ok, tgt = is_name_matched_strict(title, whitelist, is_header=True)
    if ok:
        return True, tgt
    if len(whitelist) == 1 and _header_ocr_tolerant_match(title, whitelist):
        return True, str(whitelist[0]).strip()
    return False, ""

_GROUP_KEYWORDS_RE = re.compile(r'群聊|交流群|互助群|通知群|工作群|家族群|同乡群|部门群')
_GROUP_TAIL_NAME_RE = re.compile(r'^.{0,6}(?:交流群|互助群|通知群|工作群|家族群|同乡群|部门群|群聊)$')
_HEADER_TYPING_SUFFIX_RE = re.compile(r'(?:\s*[·•]\s*输入中[.…]*|\s+(?:对方)?正在输入[.…]*)$')
_FALLBACK_VOICE_DURATION_RE = re.compile(r'^\s*(\d{1,2})\s*["”\'’″′]{1,2}\s*$')

def _has_group_member_count(text):
    if not text:
        return False
    t = str(text).strip()
    if re.search(r'[\(（]\s*\d+\s*[\)）]\s*$', t):
        return True
    name_seg = re.split(r'\s+', t, maxsplit=1)[0]
    if re.search(r'[\(（]\s*\d+\s*[\)）]$', name_seg):
        return True
    parts = re.split(r'\s+', t)
    for idx in range(1, len(parts)):
        if re.match(r'^[\(（]\s*\d+\s*[\)）]$', parts[idx]):
            return True
    return False

def is_group_chat_name(text):
    if not text:
        return False
    t = str(text).strip()
    # 1. 明确包含群聊关键词
    if _GROUP_KEYWORDS_RE.search(t):
        return True
    # 2. 群人数括号标识: 如 '吃喝玩乐(25)' / '吃喝玩乐 (25) 好的' / '产品 研发 (25)'
    return _has_group_member_count(t)

def is_name_matched_strict(contact_name, whitelist, is_header=False):
    if not contact_name or not str(contact_name).strip():
        return False, ""

    def _build_fuzzy_prefix_regex(name_clean):
        tokens = []
        for ch in name_clean:
            if ch.isspace():
                continue
            low = ch.lower()
            if low in ('0', 'o'):
                tokens.append('[0oO]')
            elif low in ('1', 'i', 'l'):
                tokens.append('[1iIlL]')
            elif re.match(r'[\^_\~\-\.\,\'\"\`\*\#\@\!\:\;\|\/\\]', ch):
                tokens.append(r'[\^_\~\-\.\,\'\"\`\*\#\@\!\:\;\|\/\\]?')
            else:
                tokens.append(re.escape(ch))
        if not tokens:
            return None
        return re.compile(r'^\s*' + r'\s*'.join(tokens), re.IGNORECASE)

    c_raw = str(contact_name).strip()

    if is_header:
        # 右栏顶栏模式：顶栏仅含纯联系人/群聊标题（不含消息预览），绝不做空格后缀前缀放行
        if is_group_chat_name(c_raw):
            return False, ""
        c_title = _HEADER_TYPING_SUFFIX_RE.sub('', c_raw).strip()
        if not c_title:
            return False, ""
        has_ellipsis = bool(re.search(r'(?:\.{2,}|…+)$', c_title))
        c_stem = re.sub(r'(?:\.{2,}|…+)$', '', c_title).strip() if has_ellipsis else c_title
        norm_title = normalize_for_match(c_title)
        norm_stem = normalize_for_match(c_stem)
        if not norm_title:
            return False, ""

        for t in whitelist:
            if not isinstance(t, str):
                continue
            t_clean = t.strip()
            if not t_clean:
                continue
            norm_w = normalize_for_match(t_clean)
            if not norm_w:
                continue
            if norm_title == norm_w:
                return True, t_clean
            # 仅当顶栏实际出现省略号截断（如超长备注 "... / …"）时允许长名前缀匹配
            if has_ellipsis and len(norm_stem) >= 3 and norm_w.startswith(norm_stem) and len(norm_w) > len(norm_stem):
                return True, t_clean
        return False, ""

    # 左栏会话项模式：可能带行首红点计数 (如 "3张三")、消息预览或窄栏省略号
    raw_variants = [c_raw]
    stripped = re.sub(r'^\d{1,2}(?=[^\d])', '', c_raw).strip()
    if stripped and stripped != c_raw:
        raw_variants.append(stripped)

    for r in raw_variants:
        # 群人数括号标识始终硬拦截，无论是否命中白名单前缀
        if _has_group_member_count(r):
            return False, ""

    for r in raw_variants:
        has_ellipsis = bool(re.search(r'(?:\.{2,}|…+)$', r))
        r_stem = re.sub(r'(?:\.{2,}|…+)$', '', r).strip() if has_ellipsis else r
        norm_ocr = normalize_for_match(r)
        norm_stem = normalize_for_match(r_stem)
        if not norm_ocr:
            continue

        for t in whitelist:
            if not isinstance(t, str):
                continue
            t_clean = t.strip()
            if not t_clean or is_group_chat_name(t_clean):
                continue

            norm_w = normalize_for_match(t_clean)
            if not norm_w:
                continue
            # 1. 严格全等（允许白名单中显式配置的单字好友如 "妈"/"爸" 精确全等匹配）
            if norm_ocr == norm_w:
                return True, t_clean
            # 单字好友仅允许精确全等，不做前缀或截断容错以防串发
            if len(norm_w) < 2 or len(norm_ocr) < 2:
                continue
            # 2. 左栏前缀精准匹配（例如 "张三 好的收到" / "张三 [图片]" / "张三 明天群聊里说"）
            if norm_ocr.startswith(norm_w):
                m = re.match(re.escape(t_clean), r, re.IGNORECASE)
                if not m:
                    fuzzy_re = _build_fuzzy_prefix_regex(t_clean)
                    m = fuzzy_re.match(r) if fuzzy_re else None
                if not m:
                    continue
                tail = r[m.end():]
                if tail and re.match(r'[0-9A-Za-z\u4e00-\u9fff_\-\.]', tail[0]):
                    continue
                # 若尾部紧跟的是独立短群名（如 "张三 工作群"），拒绝防误点进群；
                # 若是私聊消息预览中自然提及（如 "张三 明天群聊里说"），正常放行不误伤
                tail_s = tail.strip()
                if tail_s and _GROUP_TAIL_NAME_RE.match(tail_s):
                    continue
                return True, t_clean
            # 3. 窄栏长名截断容错：有省略号需 >=3 字，无省略号仅允许 >=6 字长名少 1 字（杜绝 4 字短名误配 5 字白名单）
            if has_ellipsis and len(norm_stem) >= 3 and norm_w.startswith(norm_stem) and len(norm_w) > len(norm_stem):
                if not is_group_chat_name(r):
                    return True, t_clean
            if (not has_ellipsis) and len(norm_ocr) >= 6 and norm_w.startswith(norm_ocr) and len(norm_w) <= len(norm_ocr) + 1:
                if not is_group_chat_name(r):
                    return True, t_clean

    return False, ""

def has_red_badge_by_text_anchor(arr, text_box, layout, scale=1.0):
    """
    【高精度动态几何锚定红点算法（高 DPI 自适应 + 非对称纵窗防红衣误触）】：
    以 OCR 识别出的好友名字文字 Box 为基准，按窗口实时 DPI 缩放覆盖头像右上角红点与数字红圈区域；
    水平左边界卡在 sidebar_w 以内，垂直仅覆盖昵称顶边 -18*s ~ +8*s 避开头像中下部红衣误触。
    """
    total_h = layout["total_h_px"]
    sidebar_w = int(layout.get("sidebar_w", 0) or 0)
    s = max(1.0, min(3.0, float(scale or 1.0)))

    # 获取联系人文字左边缘与顶部坐标
    txt_left_x = min(pt[0] for pt in text_box)
    txt_top_y = min(pt[1] for pt in text_box)

    # 按 DPI 比例缩放头像右上角红点与数字红圈采样空间 (x: -36*s ~ -3*s，y: -18*s ~ +8*s)
    x1 = max(sidebar_w, int(round(txt_left_x - 36.0 * s)))
    x2 = max(x1, int(round(txt_left_x - 3.0 * s)))
    y1 = max(0, int(round(txt_top_y - 18.0 * s)))
    y2 = min(total_h, int(round(txt_top_y + 8.0 * s)))

    patch = arr[y1:y2, x1:x2]
    if patch.size == 0:
        return False

    # 微信原生高纯度亮红色判定（阈值随面积按 15 * s^2 同步缩放，100% 屏保持 15px）
    min_red_px = max(15, int(round(15.0 * s * s)))
    pr, pg, pb = patch[:, :, 0].astype(int), patch[:, :, 1].astype(int), patch[:, :, 2].astype(int)
    red_mask = (pr >= 200) & (pg <= 110) & (pb <= 110) & (pr > pg + 65)
    return int(np.sum(red_mask)) >= min_red_px

def extract_active_chat_title(res, layout):
    """
    顶栏好友昵称提取（Window-Size Invariant）：
    严格锁定在 X >= chat_start_x 且 Y <= header_h，绝不下沉到聊天气泡区。
    """
    chat_start_x = layout["chat_start_x"]
    header_h = layout["header_h"]
    total_w = layout["total_w_px"]
    
    title_candidates = []
    for b, txt, sc in (res or []):
        cx = (b[0][0] + b[1][0]) / 2.0
        cy = (b[0][1] + b[2][1]) / 2.0
        t_clean = txt.strip()
        
        # 限制在聊天区顶栏非按钮区域（放宽至 0.78 以完整捕获长群名末尾的 (人数)，同时排除右上角窗口按钮）
        # 左边界严格卡在 chat_start_x：会话列表时间戳/预览在视觉上可能与顶栏同高，绝不混入标题
        if chat_start_x <= cx <= (chat_start_x + int(0.78 * (total_w - chat_start_x))) and cy <= header_h:
            if t_clean in ["最小化", "最大化", "关闭", "设置", "聊天信息", "搜索", "表情", "发送", "文件", "截图", "语音聊天", "视频聊天", "…", "...", "口", "-", "x", "X"]:
                continue
            # 会话列表时间戳偶发落入顶栏 ROI（实测曾把标题拼成「5:09 帅帅帅帅帅啊」导致误判偏离）：
            # 纯时间/日期串一律不作标题
            time_re = globals().get("_SYSTEM_TIME_RE")
            if time_re is not None and time_re.match(t_clean):
                continue
            if re.match(r'^(?:昨天|前天|今天)\s+\d{1,2}:\d{2}', t_clean):
                continue
            title_candidates.append((cx, t_clean))

    # 按水平从左到右严格排序，确保分段识别的标题词序绝对正确
    title_candidates.sort(key=lambda x: x[0])
    if not title_candidates:
        return ""
    # 只取左起连续昵称簇：右侧相隔很远的杂字/图标误识不拼进好友名
    clustered = [title_candidates[0]]
    prev_cx = title_candidates[0][0]
    for cx, t in title_candidates[1:]:
        if cx - prev_cx > 110.0:
            break
        clustered.append((cx, t))
        prev_cx = cx
    return " ".join(t for _, t in clustered)

# =============================================================================
# 5. CHROMATIC BUBBLE PARSER & MULTI-LINE AGGREGATION
# =============================================================================
BUILTIN_IGNORED_KEYWORDS = [
    "按住鼠标", "语音输入文字", "按住说话", "按Enter发送", "按Ctrl+Enter发送", "发送(S)",
    "转换中", "正在转换", "撤回了一条消息", "以下为新消息"
]

_SYSTEM_TIME_RE = re.compile(
    r'^(?:'
    r'(?:昨天|前天|今天|星期[一二三四五六日天]|周[一二三四五六日天]|上午|下午|凌晨|中午|晚上|傍晚)\s*\d{1,2}:\d{2}'
    r'|\d{4}年\d{1,2}月\d{1,2}日(?:\s*(?:上午|下午|凌晨|中午|晚上)?\s*\d{1,2}:\d{2})?'
    r'|\d{1,2}月\d{1,2}日(?:\s*(?:上午|下午|凌晨|中午|晚上)?\s*\d{1,2}:\d{2})?'
    r'|\d{1,2}:\d{2}'
    r'|\d{1,2}/\d{2}'
    r'|\d{4}-\d{2}-\d{2}(?:\s+\d{1,2}:\d{2})?'
    r')$'
)

def detect_bubble_bands(img, layout):
    """检测聊天区内所有气泡主体（我方绿底 / 对方白底），返回整窗坐标包围盒。

    - 左右边界用「每列气泡底色像素数 >= 带高 18%」收紧，不再把右侧头像误并入气泡；
    - 白色气泡底色按聊天背景亮度自适应（浅色主题纯白 >=252，深色主题略亮于背景的低饱和灰）。
    返回自上而下的 [{"x1","y1","x2","y2","kind":"green"|"white","fill":(r,g,b)}, ...]。
    """
    if img is None:
        return []
    arr = np.array(img.convert("RGB")) if img.mode != "RGB" else np.array(img)
    h_img, w_img = arr.shape[:2]
    xs = int(layout["chat_start_x"]) + 10
    ys = int(layout["header_h"]) + 10
    ye = h_img - int(layout["input_h"] * 0.70)
    if ye <= ys or w_img <= xs:
        return []
    sub = arr[ys:ye, xs:w_img]
    r = sub[:, :, 0].astype(int)
    g = sub[:, :, 1].astype(int)
    b = sub[:, :, 2].astype(int)
    lum = sub.mean(axis=2)
    sat = sub.max(axis=2).astype(int) - sub.min(axis=2).astype(int)
    # 聊天区背景色：整块聊天区按 4px 抽样取中位数（背景占比 >50%），
    # 不能用最右 8 列——那是微信窗口黑色边框/阴影，会把背景误判成全黑。
    bg_sample = sub[::4, ::4].reshape(-1, 3)
    bg_lum = float(np.median(bg_sample, axis=0).mean())
    green = (g > r + 18) & (g > b + 18) & (g > 45)
    if bg_lum > 170:
        # 浅色主题：聊天背景 ~(250,250,250)，对方白气泡实际是略暗的浅灰 ~(238,238,240)
        white = (lum >= bg_lum - 22) & (lum <= bg_lum - 4) & (sat <= 14) & (lum > 190)
    else:
        # 深色主题：对方气泡是略亮于背景的低饱和暗灰
        white = (lum > bg_lum + 3) & (lum < bg_lum + 80) & (sat <= 20)
    bands = []
    for kind, mask, fill in (("green", green, (157, 242, 159)), ("white", white, (255, 255, 255))):
        rows = np.where(mask.sum(axis=1) >= 25)[0]
        if rows.size == 0:
            continue
        runs = []
        start = prev = int(rows[0])
        for y in rows[1:]:
            y = int(y)
            if y - prev <= 6:
                prev = y
            else:
                runs.append((start, prev))
                start = prev = y
        runs.append((start, prev))
        for y1, y2 in runs:
            bh = y2 - y1 + 1
            if bh < 14 or bh > 260:
                continue
            col_cnt = mask[y1:y2 + 1].sum(axis=0)
            cols = np.where(col_cnt >= max(3, int(bh * 0.18)))[0]
            if cols.size == 0:
                continue
            c1, c2 = int(cols.min()), int(cols.max())
            if c2 - c1 < 16:
                continue
            gx1, gx2 = xs + c1, xs + c2
            gy1, gy2 = ys + y1, ys + y2
            if kind == "green":
                patch = sub[y1:y2 + 1, c1:c2 + 1].astype(int)
                gp = patch[(patch[:, :, 1] > patch[:, :, 0] + 18) & (patch[:, :, 1] > patch[:, :, 2] + 18) & (patch[:, :, 1] > 45)]
                if gp.size:
                    fill = tuple(int(v) for v in np.median(gp, axis=0))
            else:
                wp = sub[y1:y2 + 1, c1:c2 + 1].astype(int)
                wm = white[y1:y2 + 1, c1:c2 + 1]
                if wm.any():
                    fill = tuple(int(v) for v in np.median(wp[wm], axis=0))
            bands.append({"x1": gx1, "y1": gy1, "x2": gx2, "y2": gy2, "kind": kind, "fill": fill})
    bands.sort(key=lambda d: d["y1"])
    return bands


def _emoji_seed_mask(patch, band):
    """彩色 emoji 种子像素：非气泡底色 + 高饱和彩色 + 非高亮白。

    文字（黑/白/灰）饱和度低不会命中；气泡底色（绿/浅灰）被排除。
    """
    p = patch.astype(int)
    r, g, b = p[:, :, 0], p[:, :, 1], p[:, :, 2]
    chroma = p.max(axis=2) - p.min(axis=2)
    lum = p.mean(axis=2)
    if band["kind"] == "green":
        fill = (g > r + 18) & (g > b + 18) & (g > 45)
    else:
        f = band.get("fill") or (238, 238, 240)
        fill = (np.abs(r - int(f[0])) <= 10) & (np.abs(g - int(f[1])) <= 10) & (np.abs(b - int(f[2])) <= 10)
    return (~fill) & (chroma > _EMOJI_CHROMA_MIN) & (lum < _EMOJI_LUM_MAX)


def _emoji_cluster_boxes(mask, gap=4, pad=3):
    """把彩色 emoji 种子按列聚成连通块，返回带外扩边距的矩形列表 (x1,y1,x2,y2)。

    用整块外扩矩形覆盖 emoji，连深色描边/抗锯齿光晕一起抹掉；避免逐像素膨胀不够干净，
    也避免把相邻的黑色文字描边一起涂掉（外扩仅 pad 像素）。
    """
    cols = np.where(mask.any(axis=0))[0]
    if cols.size == 0:
        return []
    groups = []
    start = prev = int(cols[0])
    for c in cols[1:]:
        c = int(c)
        if c - prev <= gap:
            prev = c
        else:
            groups.append((start, prev))
            start = prev = c
    groups.append((start, prev))
    h, w = mask.shape
    boxes = []
    for x1, x2 in groups:
        ys = np.where(mask[:, x1:x2 + 1].any(axis=1))[0]
        if ys.size == 0:
            continue
        y1, y2 = int(ys.min()), int(ys.max())
        boxes.append((max(0, x1 - pad), max(0, y1 - pad), min(w - 1, x2 + pad), min(h - 1, y2 + pad)))
    return boxes


def _band_emoji_mask(arr, band):
    """气泡内部（去掉 4px 边缘，避开圆角抗锯齿）的彩色 emoji 像素掩码。

    彩色像素 = 高饱和（chroma>50）且非气泡底色；文字（黑/白/灰）饱和度低不会命中。
    返回 (像素数, 掩码或 None, 内部切片坐标 (x1,y1,x2,y2))。
    """
    x1 = max(0, int(band["x1"]) + 4)
    y1 = max(0, int(band["y1"]) + 4)
    x2 = min(arr.shape[1], int(band["x2"]) - 3)
    y2 = min(arr.shape[0], int(band["y2"]) - 3)
    if x2 - x1 < 6 or y2 - y1 < 6:
        return 0, None, (x1, y1, x2, y2)
    patch = arr[y1:y2, x1:x2]
    emoji = _emoji_seed_mask(patch, band)
    return int(emoji.sum()), emoji, (x1, y1, x2, y2)


def _ocr_emoji_bubble_text(img, band, engine=None):
    """图文混合气泡：把彩色 emoji 像素涂成气泡底色后 3x 放大 OCR，只读文字部分。

    OCR 无法识别彩色 emoji，直接识别会把 emoji 误认成“上”“?”等字符；
    先抹掉 emoji 再识别即可得到干净的文字。
    """
    arr = np.array(img.convert("RGB")) if img.mode != "RGB" else np.array(img)
    x1, y1 = max(0, int(band["x1"])), max(0, int(band["y1"]))
    x2, y2 = min(arr.shape[1], int(band["x2"]) + 1), min(arr.shape[0], int(band["y2"]) + 1)
    sub = arr[y1:y2, x1:x2].copy()
    ih, iw = sub.shape[:2]
    if ih <= 8 or iw <= 8:
        return []
    inner = sub[4:ih - 3, 4:iw - 3]
    seed = _emoji_seed_mask(inner, band)
    if seed.any():
        # 整块 emoji 外扩矩形涂成气泡底色，连深色描边/抗锯齿光晕一起抹掉，
        # 否则残留描边会被 OCR 误认成「凸」「上」「·」等字符
        fill_rgb = np.array(band["fill"], dtype=np.uint8)
        for cx1, cy1, cx2, cy2 in _emoji_cluster_boxes(seed, gap=4, pad=3):
            sub[4 + cy1:4 + cy2 + 1, 4 + cx1:4 + cx2 + 1] = fill_rgb
    crop = Image.fromarray(sub)
    scale = 3
    crop = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS)
    runner = engine if engine is not None else ocr_engine_wide
    lines = []
    for item in _ocr_engine_call(crop, runner):
        try:
            bb, txt, sc = item[0], str(item[1]).strip(), float(item[2])
        except Exception:
            continue
        if not txt or sc < _OCR_MIN_CONFIDENCE:
            continue
        lines.append(((bb[0][1] + bb[2][1]) / 2.0, bb[0][0], txt))
    if not lines:
        return []
    lines.sort(key=lambda t: (t[0], t[1]))
    rows = []  # [[cy, [(x, txt), ...]], ...] 同一行内的拆框直接拼接，不插逗号
    for cy, cx, txt in lines:
        if rows and abs(cy - rows[-1][0]) <= 10:
            rows[-1][1].append((cx, txt))
        else:
            rows.append([cy, [(cx, txt)]])
    out = []
    for _cy, items in rows:
        items.sort(key=lambda t: t[0])
        row_text = ""
        for _cx, t in items:
            row_text = _smart_join_lines(row_text, t)
        out.append(row_text)
    return out


def _band_ink_count(arr, band):
    """气泡内“文字墨迹”像素数（低饱和 + 与气泡底色亮度差 > 70），用于跳过纯色空气泡。"""
    x1, y1 = max(0, int(band["x1"])), max(0, int(band["y1"]))
    x2, y2 = min(arr.shape[1], int(band["x2"]) + 1), min(arr.shape[0], int(band["y2"]) + 1)
    patch = arr[y1:y2, x1:x2].astype(int)
    if patch.size == 0:
        return 0
    chroma = patch.max(axis=2) - patch.min(axis=2)
    lum = patch.mean(axis=2)
    fill = band["fill"]
    fill_lum = 0.299 * fill[0] + 0.587 * fill[1] + 0.114 * fill[2]
    ink = (chroma <= 45) & (np.abs(lum - fill_lum) > 70)
    if ink.shape[0] > 6 and ink.shape[1] > 6:
        ink = ink[3:-3, 3:-3]
    return int(ink.sum())


def supplement_bubble_ocr(img, layout, res, engine=None, bands=None):
    """对「有气泡但没有任何 OCR 文本」的区域补做放大识别。

    先按颜色找气泡带（我方绿色 / 对方白色），若该带内没有现有 OCR 行，
    就把整条气泡裁剪放大 3 倍再识别，补回单字符、短句等漏识内容（多行合并为一个气泡文本）。
    """
    if img is None:
        return []
    if bands is None:
        bands = detect_bubble_bands(img, layout)
    if not bands:
        return []
    arr = np.array(img.convert("RGB")) if img.mode != "RGB" else np.array(img)
    h_img, w_img = arr.shape[:2]
    runner = engine if engine is not None else ocr_engine_wide
    out = []
    for band in bands:
        gx1, gy1, gx2, gy2 = band["x1"], band["y1"], band["x2"], band["y2"]
        occupied = any(
            gx1 - 6 <= (bb[0][0] + bb[1][0]) / 2 <= gx2 + 6
            and gy1 - 6 <= (bb[0][1] + bb[2][1]) / 2 <= gy2 + 6
            for bb, _t, _s in res
        )
        if occupied:
            continue
        # 纯色空气泡（无文字墨迹像素）不必浪费一次放大 OCR
        if _band_ink_count(arr, band) < 6:
            continue
        pad = 3
        crop = img.crop((
            max(0, gx1 - pad), max(0, gy1 - pad),
            min(w_img, gx2 + pad), min(h_img, gy2 + pad),
        ))
        scale = 3
        crop = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS)
        lines = []
        for item in _ocr_engine_call(crop, runner):
            try:
                bb, txt, sc = item[0], str(item[1]).strip(), float(item[2])
            except Exception:
                continue
            if not txt or sc < _OCR_MIN_CONFIDENCE:
                continue
            cy = (bb[0][1] + bb[2][1]) / 2.0
            cx = (bb[0][0] + bb[1][0]) / 2.0
            lines.append((cy, cx, txt, sc))
        if not lines:
            continue
        joined = _join_positioned_text([(cy, cx, t) for cy, cx, t, _s in lines], row_tol=10.0)
        joined = _normalize_ocr_text(joined)
        if not joined:
            continue
        best_sc = max(s for _cy, _cx, _t, s in lines)
        box = [[gx1, gy1], [gx2, gy1], [gx2, gy2], [gx1, gy2]]
        out.append((box, joined, best_sc))
    return out


def parse_chat_bubbles_chromatic(res, img_rgb, layout, ignored_keywords=None, skip_voice_duration=True):
    res = list(res or [])
    bands = detect_bubble_bands(img_rgb, layout)
    arr = np.array(img_rgb.convert("RGB")) if img_rgb.mode != "RGB" else np.array(img_rgb)

    # ---- emoji 气泡预处理 ----
    # OCR 读不到彩色 emoji：纯 emoji 气泡会整条丢失，图文混排气泡会把 emoji 误认成“上 / ?”。
    # 按气泡几何定位彩色 emoji 像素后：纯 emoji 合成文本「[表情]」；图文混合先把 emoji 涂成底色
    # 重识别文字，再追加「[表情]」。
    emoji_bands = []
    for band in bands:
        cnt, mask, box = _band_emoji_mask(arr, band)
        if cnt >= _EMOJI_MIN_PIXELS:
            ys, xs = np.where(mask)
            if xs.size:
                span = max(int(xs.max() - xs.min()), int(ys.max() - ys.min()))
                # emoji 位于气泡垂直中部；贴着气泡顶部/底部的彩色细条是图片缩略图标题栏等
                seed_cy = box[1] + float(ys.mean())
                bh = max(1, band["y2"] - band["y1"])
                center_rel = (seed_cy - band["y1"]) / float(bh)
                if span <= _EMOJI_MAX_SPAN and 0.10 <= center_rel <= 0.90:
                    emoji_bands.append(band)
    emoji_synthetic_ids = set()
    if emoji_bands:
        def _center_in_band(bb, band, margin=6):
            cx = (bb[0][0] + bb[1][0]) / 2.0
            cy = (bb[0][1] + bb[2][1]) / 2.0
            return (band["x1"] - margin <= cx <= band["x2"] + margin
                    and band["y1"] - margin <= cy <= band["y2"] + margin)

        res = [item for item in res if not any(_center_in_band(item[0], band) for band in emoji_bands)]
        for band in emoji_bands:
            texts = _ocr_emoji_bubble_text(img_rgb, band)
            text = ""
            for t in texts:
                text = _smart_join_lines(text, t)
            text = _normalize_ocr_text(text)
            text = f"{text}[表情]" if text else "[表情]"
            bb = [[band["x1"], band["y1"]], [band["x2"], band["y1"]],
                  [band["x2"], band["y2"]], [band["x1"], band["y2"]]]
            syn = (bb, text, 0.99)
            emoji_synthetic_ids.add(id(syn))
            res.append(syn)

    # 整窗 OCR 对单字符/短句召回低：先对「有气泡无文字」的区域补识别，再统一解析
    supplemented = supplement_bubble_ocr(img_rgb, layout, res, bands=bands)
    supplemented_ids = {id(item) for item in supplemented}
    no_reocr_ids = supplemented_ids | emoji_synthetic_ids
    res = res + supplemented
    W, H = img_rgb.size
    chat_start_x = layout["chat_start_x"]
    header_h = layout["header_h"]
    input_h = layout["input_h"]
    
    # 汇总系统内置提示词 + 用户自定义屏蔽词
    all_ignored = list(BUILTIN_IGNORED_KEYWORDS)
    if ignored_keywords and isinstance(ignored_keywords, list):
        for kw in ignored_keywords:
            if kw and str(kw).strip() and str(kw).strip() not in all_ignored:
                all_ignored.append(str(kw).strip())
    
    raw_lines = []
    for item in (res or []):
        b, txt, sc = item[0], item[1], item[2]
        cx = (b[0][0] + b[1][0]) / 2.0
        cy = (b[0][1] + b[2][1]) / 2.0
        c_clean = _normalize_ocr_text(txt)
        if not c_clean:
            continue
        try:
            scf = float(sc)
        except Exception:
            scf = 0.0
        # 低置信度行是噪声（图标、贴纸边缘、残影文字）居多，直接丢弃
        if scf < _OCR_MIN_CONFIDENCE:
            continue
        # 短消息放大再识别一次：单字符/两字最容易漏（补充识别/emoji 合成文本不必重复识别）
        if len(c_clean) <= _OCR_SHORT_TEXT_LEN and id(item) not in no_reocr_ids:
            better = reocr_box(img_rgb, b)
            if better:
                better_txt = _normalize_ocr_text(better[0])
                if better_txt and (
                    len(better_txt) > len(c_clean)
                    or (len(better_txt) == len(c_clean) and better[1] > scf)
                ):
                    c_clean = better_txt
                    scf = float(better[1])
        elif id(item) not in no_reocr_ids and _needs_ocr_line_refine(c_clean, scf):
            # 中英文混排/低置信度/重复 ASCII 字符：2x 放大整行重识别，补回漏字母与真实空格
            refined = _reocr_line(img_rgb, b)
            if refined:
                cand, cand_conf = refined
                if cand and cand_conf >= 0.80:
                    if len(cand) > len(c_clean):
                        c_clean = cand
                        scf = max(scf, cand_conf)
                    elif len(cand) == len(c_clean) and scf < 0.85 and cand_conf > scf + 0.05:
                        c_clean = cand
                        scf = cand_conf
            
        # 排除系统原生 UI 提示词与屏蔽词（如鼠标悬停输入框提示、语音“转换中...”、撤回灰条等）
        if any(bad in c_clean for bad in all_ignored):
            continue
            
        # 排除顶栏乱码与非聊天文字 (纯数字如 666, 1, 520, 21 等 100% 完整保留支持)
        if any(bad in c_clean for bad in ["P以H白", "y< o O", "查看更多", "以下为新消息", "置顶聊天"]):
            continue
        
        # 严格限定在主聊天气泡区域 (顶部避开标题栏 + 15px，底部避开输入工具栏)
        if cx > (chat_start_x + 15) and (header_h + 15) < cy < (H - int(input_h * 0.70)):
            # 系统时间/日期分隔条是「居中浅灰小字」；气泡里的真实消息（如好友发来“7月28日”“20:10”）
            # 靠左或靠右对齐，按居中位置区分，避免把日期样式的真实消息误丢
            chat_center_x = (chat_start_x + W) / 2.0
            chat_width = max(1, W - chat_start_x)
            if _SYSTEM_TIME_RE.match(c_clean) and abs(cx - chat_center_x) <= 0.10 * chat_width:
                continue
            if c_clean in ["昨天", "前天", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日", "查看更多消息", "重新编辑", "发送"]:
                continue
            if any(c_clean.startswith(p) for p in ["[转账]", "微信转账", "已收款", "已被接收", "￥", "你撤回了一条消息"]):
                continue
            if "拍了拍" in c_clean:
                continue
            if skip_voice_duration:
                if mv_engine is not None and mv_engine.is_voice_duration_text(c_clean)[0]:
                    continue
                m_vd = _FALLBACK_VOICE_DURATION_RE.match(c_clean)
                if m_vd and 1 <= int(m_vd.group(1)) <= 60:
                    continue
                
            # 采样气泡底色 (外扩采样)
            min_x = max(0, int(min(pt[0] for pt in b) - 15))
            max_x = min(W, int(max(pt[0] for pt in b) + 15))
            min_y = max(0, int(min(pt[1] for pt in b) - 8))
            max_y = min(H, int(max(pt[1] for pt in b) + 8))
            
            patch = arr[min_y:max_y, min_x:max_x]
            if patch.size == 0:
                continue
            pr, pg, pb = patch[:, :, 0].astype(int), patch[:, :, 1].astype(int), patch[:, :, 2].astype(int)
            green_mask = (pg > pr + 18) & (pg > pb + 18) & (pg > 45)
            has_green_bg = np.sum(green_mask) > 15
            
            box_left = min(pt[0] for pt in b)
            box_right = max(pt[0] for pt in b)
            
            # 真彩底色判定：绿底 100% 我发，非绿底偏左侧 100% 好友发
            is_incoming = (not has_green_bg) and (box_left < (chat_start_x + int(0.55 * (W - chat_start_x))))
            raw_lines.append((cy, box_left, box_right, is_incoming, c_clean))
            
    # 按行聚类后从左到右排序，避免同一行被 OCR 拆成两框时倒序拼接
    raw_lines.sort(key=lambda x: (round(x[0] / 14.0), x[1]))
    
    # 智能多行气泡垂直合并：同侧 + 对齐边接近（好友看左边、我方看右边）+ 垂直接近
    # 才算同一个气泡；只按距离会把相邻的两条消息并成一条。
    merged_bubbles = []
    for cy, b_left, b_right, is_inc, text in raw_lines:
        prev = merged_bubbles[-1] if merged_bubbles else None
        same_bubble = False
        if prev and is_inc == prev['is_incoming'] and abs(cy - prev['last_y']) < 40:
            # 气泡内文字左对齐：不管好友还是我方，折行后的各行左边缘都对齐到气泡内边距，
            # 右边缘却随每行字数变化（长消息第 3 行很短），所以统一用左边缘判定
            same_bubble = abs(b_left - prev['edge']) <= 14
        if same_bubble:
            prev['text'] = _smart_join_lines(prev['text'], text)
            prev['last_y'] = cy
        else:
            merged_bubbles.append({
                'is_incoming': is_inc,
                'first_y': cy,
                'last_y': cy,
                'edge': b_left,
                'text': text,
            })
            
    return merged_bubbles

def extract_pending_incoming_messages(chat_bubbles):
    """
    夹层未读穿透回溯算法 (Bubble Penetration Scanner):
    寻找最后一条我方绿底气泡 (last_outgoing_idx)，
    将其下方所有的好友连发气泡全部完整聚合提取！
    """
    if not chat_bubbles:
        return [], ""
        
    last_outgoing_idx = -1
    for i in range(len(chat_bubbles) - 1, -1, -1):
        if not chat_bubbles[i]['is_incoming']:
            last_outgoing_idx = i
            break
            
    if last_outgoing_idx == -1:
        pending_bubbles = [b for b in chat_bubbles if b['is_incoming']]
    else:
        pending_bubbles = [b for b in chat_bubbles[last_outgoing_idx + 1:] if b['is_incoming']]
        
    texts = [b['text'].strip() for b in pending_bubbles if b['text'].strip()]
    combined_text = "，".join(texts)
    return pending_bubbles, combined_text

# =============================================================================
# 6. 纯转发引擎（把好友消息推送到 webhook）
# =============================================================================
# =============================================================================
# noway 双向转发（2026-12-19 用户要求写死 + 推送式，不轮询）
# 为什么写死：控制中心 GUI 每次启动都会按界面输入框重写 wechat_config_dev.json，
# 把 webhook 地址覆盖回旧值（实测 15:10 被覆盖成 18080，消息全丢）。
# 为什么推送：noway 命令执行完直接调本机回调（POST /noway/reply），
# 机器人不再轮询它的聊天流。
# =============================================================================
NOWAY_PORT = 6656
NOWAY_ROOT_URL = f"http://127.0.0.1:{NOWAY_PORT}"
NOWAY_API_BASE = NOWAY_ROOT_URL + "/api/chat"
NOWAY_BEARER = "test-chat-token"
# 运维端点 /api/ops/* 用的是 AUTH_TOKEN（不是聊天用的 CHAT_TOKEN）。
# 本地两种启动方式给的 token 不同（.env = test-chat-token；GUI 拉起 = test-auth-token），
# 按顺序尝试，谁 200 用谁。环境变量 NOWAY_AUTH_TOKEN 优先。
NOWAY_OPS_BEARERS = [
    t for t in (os.environ.get("NOWAY_AUTH_TOKEN"), "test-chat-token", "test-auth-token") if t
]
# 暂停请求节流：同一分钟内多次发送失败只打一次暂停
_NOWAY_PAUSE_AT = [0.0]


def pause_noway(reason=""):
    """消息发不出去时暂停 noway 运行（等同 IM ？暂停 / POST /api/ops/pause）。

    只在「最终放弃一条消息」时调用；60s 内重复失败只发一次请求。
    失败只记日志，绝不影响微信侧的收尾流程。返回 (ok, detail)。
    """
    now = time.time()
    if now - _NOWAY_PAUSE_AT[0] < 60:
        return True, "throttled"
    _NOWAY_PAUSE_AT[0] = now
    last = ""
    for bearer in NOWAY_OPS_BEARERS:
        try:
            resp = requests.post(
                NOWAY_ROOT_URL + "/api/ops/pause",
                json={},
                headers={"Authorization": "Bearer " + bearer},
                timeout=3.0,
            )
            if 200 <= resp.status_code < 300:
                log(f"⏸ [Noway] 微信消息发不出去，已暂停 noway 运行（{reason}）: {resp.text[:140]}")
                return True, ""
            last = f"HTTP {resp.status_code}: {resp.text[:120]}"
            if resp.status_code != 401:
                break  # 非鉴权错误就没必要换 token 再试
        except Exception as e:
            last = str(e)
    log(f"⚠️ [Noway] 暂停失败: {last}")
    return False, last
NOWAY_REPLY_LISTEN = ("127.0.0.1", 18081)
NOWAY_REPLY_PATH = "/noway/reply"
# noway 推送回来的执行结果（HTTP 线程入队，主循环发给微信）
NOWAY_REPLY_QUEUE = queue.Queue()
# 入队唤醒事件：HTTP 回调线程 put 后 set()；主循环等待休眠时立刻醒来发微信，
# 不必空等 check_interval_seconds（默认 0.8s）整段间隔。
NOWAY_REPLY_WAKE = threading.Event()
# 进程内微信真实发送串行锁：后台 Noway 回发 worker、输入框探针、GUI 手动发送共用。
# 防止多线程同时抢剪贴板/焦点/输入框造成串发。send_reply_instant 本体不引用此锁（回归测试沙箱直接抽取它）。
WECHAT_SEND_LOCK = threading.Lock()
# ── Noway 回发独立后台 worker（2026-12-23）：
# 把微信发送从主扫描剥离，避免剪贴板重试卡死主循环几十秒；锁屏/剪贴板被占时暂存补发不丢回执。
_NOWAY_WORKER_EVENT = threading.Event()       # 仅 worker 使用（入队即唤醒）
_NOWAY_WORKER_GUARD = threading.Lock()
_NOWAY_REPLY_WORKER = {"th": None}
_NOWAY_SEND_ACTIVE = [False]                  # 后台 worker 正在真实操作微信（主扫描据此避让）
_NOWAY_LAST_LOCK_MISS = [False]               # 上一次 _send_noway_reply 未拿到发送锁未实际执行
_NOWAY_TEXT_ENV_MAX_AGE_SEC = 1800.0          # 纯环境阻塞（零微信输入动作）最长暂存 30 分钟
_NOWAY_TEXT_MAX_AGE_SEC = 600.0               # 进入真实发送尝试后最长持续 10 分钟
_NOWAY_TEXT_MAX_ATTEMPTS = 8                  # 文本真实发送最多尝试 8 次（单次内部还有多通道尝试）
_NOWAY_IMG_MAX_AGE_SEC = 300.0                # 图片真实发送尝试最长 5 分钟
_NOWAY_IMG_MAX_ATTEMPTS = 4                   # 图片真实发送最多 4 次（保守防重发图，仍宽于旧版 2 次）
# 发送回发后短暂跳过高开销的 OCR 扫描：发完一条会 reset 缓存，若立刻整窗 OCR 自己刚发出的
# 气泡（0.5~1.5s），期间新到的 noway 推送只能干等。冷却期内仍优先处理队列/读库转发。
SCAN_SKIP_OCR_UNTIL = 0.0
# 顶栏 OCR 像素缓存：(layout_sig, rois["header"] 区域 MD5, res_header)
# 顶栏标题像素不变时直接复用上次 OCR 结果（一次 ocr_header 实测约 180~320ms）；
# 发送前核验与后台扫描共用，切换聊天/尺寸变化时自动失效重算。
_HEADER_OCR_CACHE = None


def _invalidate_header_ocr_cache():
    global _HEADER_OCR_CACHE
    _HEADER_OCR_CACHE = None


def get_header_ocr_cached(img, layout):
    global _HEADER_OCR_CACHE
    try:
        arr = np.asarray(img)
        H, W = arr.shape[:2]
        rois = get_wechat_roi_boxes(layout)
        x1, y1, x2, y2 = rois["header"]
        h = hashlib.md5(arr[y1:y2, x1:x2].tobytes()).hexdigest()
        sig = (
            int(W), int(H),
            int(layout.get("sidebar_w", 0)), int(layout.get("chat_start_x", 0)),
            int(layout.get("header_h", 0)), int(layout.get("input_h", 0)),
        )
        c = _HEADER_OCR_CACHE
        if c is not None and c[0] == sig and c[1] == h:
            # 非空结果长期缓存；空结果只做 1.2s 极短负缓存，防止 VLM 每次 1.7s 的调用以 0.5s 间隔
            # 无休止打满单个推理槽位，饿死侧栏/发送核验等其他 OCR 请求（负缓存不会长期固化空结果）
            if c[2] or (len(c) >= 4 and (time.time() - c[3]) < 1.2):
                return c[2]
        res = ocr_header(img, layout)
        # 只长期缓存非空结果：偶发 OCR 返回空（引擎瞬态/画面半渲染）若长期缓存下来，
        # 在顶栏像素不变期间会一直复用空结果 → 误报「顶栏未识别到标题」并触发整轮纠偏。
        if res:
            _HEADER_OCR_CACHE = (sig, h, res, time.time())
        else:
            _HEADER_OCR_CACHE = (sig, h, [], time.time())
        return res
    except Exception:
        try:
            return ocr_header(img, layout)
        except Exception:
            return []
# 已转发、还没收到结果的「命令」数：只有 > 0 时才把命令回执回发微信，
# 避免把启动通知/定时告警也转发给好友。at = 最近一次转发时刻（超时自动作废）。
# 接管会话流（noway 报文带 push=true：移交摘要/对方消息/我方回显/离开留痕）
# 不受此计数约束（无条件回发），也不消耗它。
NOWAY_AWAITING = {"n": 0, "at": 0.0}
# 最近一次转发的好友名（回发目标）
NOWAY_LAST_TARGET = {"name": ""}
# 回发失败后的退避时间戳：避免 drain 在同一轮里对同一个失败结果空转重试
_NOWAY_REPLY_NEXT_TRY = [0.0]
_NOWAY_REPLY_SERVER = {"srv": None, "thread": None}

# 运行状态快照：启动自检通知与状态展示使用（不改动转发语义）
BOT_STARTED_AT = time.time()
BOT_RUNTIME_STATE = {
    "listener_ok": False,
    "listener_error": "",
    "db_mode": "init",   # init / db / ocr / disabled / unavailable
    "db_healthy": False,
    "db_error": "",
    "db_targets": [],
    "wechat_found": False,
    "wechat_iconic": False,
    "wechat_hwnd": None,
    "wechat_ver": None,
    "loop_errors": 0,
    "loop_error_streak": 0,
    "last_loop_error": "",
}
# 启动就绪通知：直接作为一条微信消息发给通知对象（不再走 noway /internal-notify）
_STARTUP_NOTIFY_STATE = {
    "sent": False,
    "sent_listener_ok": False,
    "recovery_sent": False,
    "attempts": 0,
    "last_error": "",
    "last_log_at": 0.0,
    "last_log_err": "",
}
_LISTENER_RETRY = {"next_try": 0.0, "last_error": "", "last_log_at": 0.0}
_WEBHOOK_FAIL_LOG = {"at": 0.0, "msg": ""}
_LOOP_ERROR_LOG = {"at": 0.0, "msg": ""}

# =============================================================================
# 读库接收（微信 4.x 本地加密数据库只读轮询，替代 OCR 做“收到新消息”的检测）
# 配置独立放在 wechat_db_source.json（GUI 只重写 wechat_config_dev.json，不会覆盖它）
# =============================================================================
DB_RECEIVER = None
DB_INCOMING_NEXT_TRY = [0.0]
DB_RECEIVER_STATUS = {"mode": "init", "healthy": False, "targets": [], "error": ""}


def _db_receiver_covers(target):
    rx = DB_RECEIVER
    try:
        if rx is None or not target:
            return False
        if rx.covers_target(target):
            return True
        # 顶栏/侧栏 OCR 名字可能有细微差异：按与界面相同的白名单匹配规则再确认一次
        names = rx.covered_target_names()
        if not names:
            return False
        return bool(is_name_matched_strict(str(target), names)[0])
    except Exception:
        return False


def _db_capture_outgoing_cursor(target):
    rx = DB_RECEIVER
    try:
        if rx is not None and target and rx.covers_target(target):
            return rx.capture_cursor(target)
    except Exception:
        pass
    return None


def _db_expect_outgoing(target, text, since_cursor):
    rx = DB_RECEIVER
    try:
        if rx is not None and since_cursor is not None:
            rx.expect_outgoing(target, text, since_cursor)
    except Exception:
        pass


def _db_capture_outgoing_snap(target):
    """抓取发送前各会话表游标快照，供同步读库验收（文字 local_type=1 / 图片 local_type=3）。"""
    rx = DB_RECEIVER
    try:
        if rx is not None and rx.can_verify_outgoing(target):
            return rx.capture_outgoing_snapshot(target)
    except Exception:
        pass
    return None


def _db_sync_verify(target, kind, text, snap, timeout=2.8):
    """同步读库确认刚发的消息真实入库；离屏/遮挡导致抓图失真时不靠像素瞎猜。"""
    rx = DB_RECEIVER
    if rx is None or not snap:
        return {"status": "unavailable"}
    try:
        return rx.wait_outgoing(target, kind, text if kind != "image" else None, snap, timeout=timeout)
    except Exception:
        return {"status": "unavailable"}


def init_db_receiver(cfg):
    """启动读库线程；首次取密钥/基线同步等待最多 12s，失败则回退到 OCR 转发。

    返回状态摘要 dict：
      mode: "db"（读库接管）/ "ocr"（降级界面 OCR）/ "disabled"（配置关闭）/ "unavailable"（模块缺失）
      healthy / targets / error
    """
    global DB_RECEIVER, DB_RECEIVER_STATUS
    DB_RECEIVER = None
    status = {"mode": "ocr", "healthy": False, "targets": [], "error": ""}

    def _finish(st):
        global DB_RECEIVER_STATUS
        BOT_RUNTIME_STATE["db_mode"] = st["mode"]
        BOT_RUNTIME_STATE["db_healthy"] = bool(st.get("healthy"))
        BOT_RUNTIME_STATE["db_error"] = str(st.get("error") or "")
        BOT_RUNTIME_STATE["db_targets"] = list(st.get("targets") or [])
        DB_RECEIVER_STATUS = dict(st)
        return st

    if _WeChatDbReceiver is None:
        err = f"模块加载失败（{_DB_SOURCE_IMPORT_ERROR}）"
        log(f"⚠️ [读库接收] {err}，继续使用界面 OCR")
        return _finish({"mode": "unavailable", "healthy": False, "targets": [], "error": err})
    try:
        db_cfg = _load_db_source_config(DB_SOURCE_CONFIG_FILE)
    except Exception as e:
        err = f"配置读取失败（{e}）"
        log(f"⚠️ [读库接收] {err}，继续使用界面 OCR")
        return _finish({"mode": "ocr", "healthy": False, "targets": [], "error": err})
    if not db_cfg.get("enabled", True):
        log("ℹ️ [读库接收] wechat_db_source.json 中 enabled=false，仅使用界面 OCR")
        return _finish({"mode": "disabled", "healthy": False, "targets": [], "error": ""})
    if cfg.get("whitelist_mode", True):
        target_names = [str(w).strip() for w in (cfg.get("whitelist") or []) if str(w).strip()]
    else:
        target_names = []
    try:
        rx = _WeChatDbReceiver(db_cfg, target_names=target_names, log_fn=log)
        DB_RECEIVER = rx
        rx.start(wait_seconds=12.0)
    except Exception as e:
        err = f"启动异常（{e}）"
        log(f"⚠️ [读库接收] {err}，继续使用界面 OCR 兜底")
        return _finish({"mode": "ocr", "healthy": False, "targets": [], "error": err})
    if rx.healthy:
        try:
            covered = rx.covered_target_names() or target_names
        except Exception:
            covered = target_names
        log("✅ [读库接收] 已接管白名单好友的新消息检测与 noway 转发（回复仍走界面自动化；OCR 仅兜底/发送纠偏）")
        return _finish({"mode": "db", "healthy": True, "targets": list(covered), "error": ""})
    err = "暂未连接成功，后台自动重试"
    try:
        last_err = str(getattr(rx, "_last_err_msg", "") or "").strip()
        if last_err:
            err = last_err
    except Exception:
        pass
    log("⚠️ [读库接收] 暂未连接成功，先用界面 OCR 转发，后台自动重试（恢复后自动切回读库）")
    return _finish({"mode": "ocr", "healthy": False, "targets": [], "error": err})


def process_db_incoming(cfg, hwnd, rect, layout):
    """把读库线程发现的新消息逐条推给 noway（不阻塞等回执）。

    返回 True 表示已直接发送了一条 noway 回包（窗口已变动，调用方需重置缓存并重扫）。
    noway 回执改由入队唤醒事件驱动：HTTP 回调 set() → 主循环醒来 → scan 开头
    drain_noway_replies 统一发，转发完立即返回不拖住后续接管流。
    """
    rx = DB_RECEIVER
    if rx is None or time.time() < DB_INCOMING_NEXT_TRY[0]:
        return False
    items = []
    while len(items) < 50:
        item = rx.get_incoming_nowait()
        if item is None:
            break
        items.append(item)
    if not items:
        return False

    for idx, item in enumerate(items):
        target = str(item.get("target") or "")
        text = str(item.get("text") or "")
        image_count = int(item.get("image_count") or 0)
        if not target:
            continue
        if forward_message_to_webhook(cfg, target, text, image_count):
            NOWAY_AWAITING["n"] += 1
            NOWAY_AWAITING["at"] = time.time()
            NOWAY_LAST_TARGET["name"] = target
            preview = text[:60] if text else f"[图片/表情 x{image_count}]"
            log(f"📤 [读库转发] 已把【{target}】的消息推给 noway: {preview}")
        else:
            # 转发失败：当前及之后尚未处理的项按原顺序放回队首重试
            for rest in items[idx:]:
                rx.requeue_incoming(rest)
            DB_INCOMING_NEXT_TRY[0] = time.time() + 0.5
            break

    # 不再阻塞等 noway 回执（原先 get(timeout=2.0) 会拖住主循环、让同时到达的
    # 接管流推送在队列里干等）：回执到达时回调线程 set() 唤醒事件，主循环立刻
    # 在下一轮 scan 开头的 drain_noway_replies 里统一发。
    return False


def _log_webhook_fail(msg):
    """转发失败日志节流：同内容 5s 内只打一次，避免 noway 短暂不可达时刷屏。"""
    now = time.time()
    if msg != _WEBHOOK_FAIL_LOG["msg"] or now - _WEBHOOK_FAIL_LOG["at"] >= 5.0:
        _WEBHOOK_FAIL_LOG["msg"] = msg
        _WEBHOOK_FAIL_LOG["at"] = now
        log(msg)


def forward_message_to_webhook(cfg, sender, text, image_count=0):
    """把好友消息转发到 noway 的 /api/chat/send（地址/令牌写死，见 NOWAY_* 常量）。

    cfg 参数保留只为兼容调用点：不再读 webhook 配置（GUI 会覆盖 json）。
    payload 带 noway 需要的 content / msg_type（其它接收端会忽略多余字段）。
    返回 True 表示 noway 返回 2xx（调用方据此记去重签名）。
    """
    _touch_wechat_activity()  # 有收发活动时，输入框探针让路
    del cfg
    noway_content = text or ("[微信图片 x%d]" % int(image_count or 0) if image_count else "[微信消息]")
    payload = {
        "source": "wechat",
        "sender": sender,
        "text": text or "",
        "image_count": int(image_count or 0),
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        # noway /api/chat/send 的入参字段（msg_type=1 文本）
        "content": noway_content,
        "msg_type": 1,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": "Bearer " + NOWAY_BEARER,
    }
    try:
        resp = requests.post(NOWAY_API_BASE + "/send", data=body, headers=headers, timeout=3.0)
        if 200 <= resp.status_code < 300:
            _WEBHOOK_FAIL_LOG["msg"] = ""
            _WEBHOOK_FAIL_LOG["at"] = 0.0
            log(f"🔗 [Webhook] 已转发【{sender}】的消息 → HTTP {resp.status_code}")
            return True
        _log_webhook_fail(f"⚠️ [Webhook] 转发【{sender}】失败 HTTP {resp.status_code}: {resp.text[:120]}")
    except Exception as e:
        _log_webhook_fail(f"⚠️ [Webhook] 转发【{sender}】异常: {e}")
    return False


class _NowayReplyHandler(BaseHTTPRequestHandler):
    """noway 回调：POST /noway/reply。

    文本：{"text": "...", "push": bool}；图片：{"image_path": "D:\\...\\shot.png", "url": ..., "width": .., "height": ..,
    "delete_after_send": true, "push": bool}（noway 截图/聊天图片只落盘不上 OSS，图片回发必须带本机文件路径供
    剪贴板读取；只有截图目录里的图才带 delete_after_send=true，成功发出后由后台删除）。
    push=true = 接管会话流（移交摘要/对方消息/我方回显/离开留痕），无条件回发微信；
    push=false = 命令回执，仅在机器人等待命令结果时回发。
    """

    def do_POST(self):
        if self.path.split("?")[0] != NOWAY_REPLY_PATH:
            self.send_response(404)
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or 0)
        item = None
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
            text = str(data.get("text") or "").strip()
            image_path = str(data.get("image_path") or "").strip()
            delete_after_send = bool(data.get("delete_after_send"))
            push = bool(data.get("push"))
            if image_path:
                item = {
                    "type": "image",
                    "image_path": image_path,
                    "text": text,
                    "delete_after_send": delete_after_send,
                    "push": push,
                }
                log(f"🤖 [Noway] 收到图片回发回调: {image_path}（发后删除={delete_after_send}，接管流={push}）")
            elif text:
                item = {"type": "text", "text": text, "push": push}
        except Exception:
            item = None
        if item is not None:
            NOWAY_REPLY_QUEUE.put(item)
            NOWAY_REPLY_WAKE.set()
            _NOWAY_WORKER_EVENT.set()
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _noway_listener_alive():
    srv = _NOWAY_REPLY_SERVER.get("srv")
    if srv is None:
        return False
    th = _NOWAY_REPLY_SERVER.get("thread")
    return th is not None and th.is_alive()


def start_noway_reply_listener():
    """启动本机回调监听（noway 命令执行完把结果推到这里，不再轮询）。

    失败时记录状态并返回 False（由主循环按退避节奏重试，避免端口被占永久哑掉）。
    """
    if _NOWAY_REPLY_SERVER["srv"] is not None:
        if _noway_listener_alive():
            BOT_RUNTIME_STATE["listener_ok"] = True
            BOT_RUNTIME_STATE["listener_error"] = ""
            return True
        # 监听线程意外退出：关闭旧 socket 后重建
        try:
            _NOWAY_REPLY_SERVER["srv"].server_close()
        except Exception:
            pass
        _NOWAY_REPLY_SERVER["srv"] = None
        _NOWAY_REPLY_SERVER["thread"] = None
        BOT_RUNTIME_STATE["listener_ok"] = False
        BOT_RUNTIME_STATE["listener_error"] = "监听线程已退出，正在重建"
    host, port = NOWAY_REPLY_LISTEN
    try:
        srv = ThreadingHTTPServer((host, port), _NowayReplyHandler)
    except OSError as e:
        err = f"{host}:{port} {e}"
        BOT_RUNTIME_STATE["listener_ok"] = False
        BOT_RUNTIME_STATE["listener_error"] = err
        now = time.time()
        if err != _LISTENER_RETRY["last_error"] or now - _LISTENER_RETRY["last_log_at"] >= 30.0:
            _LISTENER_RETRY["last_error"] = err
            _LISTENER_RETRY["last_log_at"] = now
            log(f"⚠️ [Noway] 回调监听启动失败（{err}），稍后自动重试")
        return False
    srv.daemon_threads = True
    th = threading.Thread(target=srv.serve_forever, name="noway-reply-listener", daemon=True)
    th.start()
    _NOWAY_REPLY_SERVER["srv"] = srv
    _NOWAY_REPLY_SERVER["thread"] = th
    BOT_RUNTIME_STATE["listener_ok"] = True
    BOT_RUNTIME_STATE["listener_error"] = ""
    _LISTENER_RETRY["next_try"] = 0.0
    _LISTENER_RETRY["last_error"] = ""
    log(f"🤖 [Noway] 回调监听已启动：http://{host}:{port}{NOWAY_REPLY_PATH}")
    # 启动自检时若通知里已写明「回调监听未启动」，恢复后补发一条更新（不重复推）
    if (
        _STARTUP_NOTIFY_STATE.get("sent")
        and not _STARTUP_NOTIFY_STATE.get("sent_listener_ok")
        and not _STARTUP_NOTIFY_STATE.get("recovery_sent")
    ):
        _STARTUP_NOTIFY_STATE["recovery_sent"] = True
        threading.Thread(
            target=_send_listener_recovered_notice,
            name="startup-notify-recovered",
            daemon=True,
        ).start()
    return True


def ensure_noway_reply_listener():
    """主循环调用：回调监听未启动/线程已死时按 5s 间隔重试，不阻塞主循环。"""
    ensure_noway_reply_worker()
    if _noway_listener_alive():
        if not BOT_RUNTIME_STATE.get("listener_ok"):
            BOT_RUNTIME_STATE["listener_ok"] = True
            BOT_RUNTIME_STATE["listener_error"] = ""
        return True
    if _NOWAY_REPLY_SERVER.get("srv") is not None:
        # 线程死了：立即重建（不等待 5s 退避）
        _LISTENER_RETRY["next_try"] = 0.0
    now = time.time()
    if now < _LISTENER_RETRY["next_try"]:
        return False
    _LISTENER_RETRY["next_try"] = now + 5.0
    return start_noway_reply_listener()


def _noway_probe(timeout=1.5):
    """探测本地 noway 服务是否可达（GET / 健康端点）。返回 (ok, error)。"""
    try:
        resp = requests.get(NOWAY_ROOT_URL + "/", timeout=timeout)
        if 200 <= resp.status_code < 300:
            return True, ""
        return False, f"HTTP {resp.status_code}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def _noway_port_listening(timeout=0.3):
    """只做 TCP 连接探测：判断本地 noway 后端是否已启动（端口在监听）。"""
    try:
        with socket.create_connection(("127.0.0.1", NOWAY_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_noway_if_started(timeout=1.5):
    """noway 未启动时直接返回未启动，不做 HTTP 可达性探测；已启动才探测是否可达。

    返回 (started, ok, err)。
    """
    if not _noway_port_listening():
        return False, False, ""
    ok, err = _noway_probe(timeout=timeout)
    return True, ok, err


def _update_wechat_state(hwnd, ver):
    iconic = False
    if hwnd:
        try:
            iconic = bool(user32.IsIconic(hwnd))
        except Exception:
            iconic = False
    BOT_RUNTIME_STATE["wechat_found"] = bool(hwnd)
    BOT_RUNTIME_STATE["wechat_hwnd"] = hwnd
    BOT_RUNTIME_STATE["wechat_ver"] = ver
    BOT_RUNTIME_STATE["wechat_iconic"] = iconic


def _check_wechat_window():
    """启动自检：微信窗口是否存在 / 是否最小化。"""
    try:
        hwnd, ver = get_wechat_hwnd()
    except Exception:
        hwnd, ver = None, None
    _update_wechat_state(hwnd, ver)
    return bool(hwnd), ver, bool(BOT_RUNTIME_STATE.get("wechat_iconic"))


def _refresh_runtime_db_state():
    """通知发送前按读库接收器当前状态刷新摘要（后台重连成功时通知也能反映真实状态）。"""
    rx = DB_RECEIVER
    if rx is None:
        return
    try:
        if rx.healthy:
            targets = rx.covered_target_names()
            BOT_RUNTIME_STATE["db_mode"] = "db"
            BOT_RUNTIME_STATE["db_healthy"] = True
            BOT_RUNTIME_STATE["db_error"] = ""
            if targets:
                BOT_RUNTIME_STATE["db_targets"] = list(targets)
    except Exception:
        pass


def _startup_notify_text(cfg, noway_ok=True, noway_err="", noway_started=True):
    """启动通知文本：只报整体就绪状态和真正阻塞发送的异常，不逐项罗列必需组件。

    noway 后端不是必须启动的：未启动只在同一行提示，不算「暂不可发送」；
    已启动但探测不可达才作为异常原因。
    """
    st = BOT_RUNTIME_STATE
    listener_ok = bool(st.get("listener_ok"))
    wechat_found = bool(st.get("wechat_found"))
    wechat_iconic = bool(st.get("wechat_iconic"))

    problems = []
    if not listener_ok:
        problems.append("回调监听未启动")
    if not wechat_found:
        problems.append("未检测到微信窗口")
    elif wechat_iconic:
        problems.append("微信窗口已最小化（转发暂停）")
    if noway_started and not noway_ok:
        problems.append("noway 暂不可达")

    if problems:
        return "⚠️ 微信转发服务已启动，但暂不可发送：" + "、".join(problems)
    if not noway_started:
        return "✅ 微信转发服务已启动（noway 未启动）"
    return "✅ 微信转发服务已就绪，消息可以发送"


def _startup_notify_target(cfg):
    """启动通知的微信接收对象：优先配置 startup_notify_target，未配置用白名单首位好友。"""
    try:
        explicit = str((cfg or {}).get("startup_notify_target") or "").strip()
    except Exception:
        explicit = ""
    if explicit:
        return explicit
    try:
        for w in ((cfg or {}).get("whitelist") or []):
            name = str(w).strip()
            if name:
                return name
    except Exception:
        pass
    return "文件传输助手"


def send_startup_notify_wechat(cfg, text):
    """把启动/恢复通知直接作为一条微信消息发出（不经过 noway，不依赖 noway 在线）。

    复用真实发送链路（含读库验收、离屏临时移回、焦点/剪贴板还原），发送期间置
    `_NOWAY_SEND_ACTIVE` 让主扫描避让，避免抢占输入框。返回 (ok, err)。
    """
    text = str(text or "").strip()
    if not text:
        return False, "通知内容为空"
    target = _startup_notify_target(cfg)
    if not target:
        return False, "没有可用的微信通知对象"
    try:
        env_block = _noway_env_block_reason()
    except Exception as env_err:
        env_block = f"环境预检异常：{env_err}"
    if env_block:
        return False, env_block
    hwnd = _noway_resolve_wechat_hwnd()
    if not hwnd:
        return False, "未找到微信窗口"
    _NOWAY_SEND_ACTIVE[0] = True
    try:
        result = send_reply_serialized(hwnd, None, None, target, text, lock_timeout=30.0)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    finally:
        _NOWAY_SEND_ACTIVE[0] = False
    if result is None:
        return False, "发送锁被其他发送占用"
    if not result:
        return False, "微信消息发送未成功"
    return True, ""


def _startup_notify_worker(cfg):
    """启动就绪通知后台线程：直接发成微信消息；暂发不出时退避重试（不依赖 noway 在线）。"""
    attempts = 0
    backoff = 2.0
    while True:
        attempts += 1
        _STARTUP_NOTIFY_STATE["attempts"] = attempts
        _refresh_runtime_db_state()
        noway_started, noway_ok, noway_err = _probe_noway_if_started(timeout=1.5)
        text = _startup_notify_text(
            cfg, noway_ok=noway_ok, noway_err=noway_err, noway_started=noway_started
        )
        target = _startup_notify_target(cfg)
        ok, err = send_startup_notify_wechat(cfg, text)
        if ok:
            _STARTUP_NOTIFY_STATE["sent"] = True
            _STARTUP_NOTIFY_STATE["sent_listener_ok"] = bool(BOT_RUNTIME_STATE.get("listener_ok"))
            _STARTUP_NOTIFY_STATE["last_error"] = ""
            log(f"📣 [启动通知] 已直接发送微信消息给【{target}】（第 {attempts} 次尝试）")
            return
        _STARTUP_NOTIFY_STATE["last_error"] = err
        now = time.time()
        if (
            attempts == 1
            or err != _STARTUP_NOTIFY_STATE.get("last_log_err")
            or now - _STARTUP_NOTIFY_STATE.get("last_log_at", 0.0) >= 60.0
        ):
            _STARTUP_NOTIFY_STATE["last_log_err"] = err
            _STARTUP_NOTIFY_STATE["last_log_at"] = now
            log(f"⚠️ [启动通知] 发送微信消息失败（第 {attempts} 次）：{err}，{int(backoff)}s 后重试")
        time.sleep(backoff)
        backoff = min(30.0, backoff * 1.6)


def _send_listener_recovered_notice():
    """启动通知发出后回调监听才恢复：补发一条更新（直接发成微信消息）。"""
    try:
        cfg = load_config()
        _refresh_runtime_db_state()
        noway_started, noway_ok, noway_err = _probe_noway_if_started(timeout=1.5)
        text = _startup_notify_text(
            cfg, noway_ok=noway_ok, noway_err=noway_err, noway_started=noway_started
        )
        target = _startup_notify_target(cfg)
        ok, err = send_startup_notify_wechat(cfg, text)
        if ok:
            log(f"📣 [启动通知] 回调监听已恢复，已补发就绪状态微信消息给【{target}】")
        else:
            log(f"⚠️ [启动通知] 回调监听恢复通知微信消息发送失败：{err}")
    except Exception as e:
        log(f"⚠️ [启动通知] 回调监听恢复通知异常：{e}")


def _run_startup_self_check(cfg, db_status=None):
    """启动自检：刷新微信窗口状态并后台发送就绪通知（不阻塞主循环）。"""
    _check_wechat_window()
    if isinstance(db_status, dict):
        BOT_RUNTIME_STATE["db_mode"] = db_status.get("mode", BOT_RUNTIME_STATE["db_mode"])
        BOT_RUNTIME_STATE["db_healthy"] = bool(db_status.get("healthy"))
        BOT_RUNTIME_STATE["db_error"] = str(db_status.get("error") or "")
        BOT_RUNTIME_STATE["db_targets"] = list(db_status.get("targets") or [])
    cfg_snapshot = dict(cfg) if isinstance(cfg, dict) else {}
    threading.Thread(
        target=_startup_notify_worker,
        args=(cfg_snapshot,),
        name="startup-notify",
        daemon=True,
    ).start()


def _noway_push_target():
    """接管会话流（push=true）的回发目标。

    接管流不是命令回执，不依赖 NOWAY_AWAITING；目标优先最近一次好友，
    缺失时（机器人刚重启、还没收到任何入站）回落白名单好友。
    """
    name = str(NOWAY_LAST_TARGET.get("name") or "").strip()
    if name:
        return name
    try:
        cfg = load_config()
        wl = [str(w).strip() for w in (cfg.get("whitelist") or []) if str(w).strip()]
        if wl:
            return wl[0]
    except Exception:
        pass
    return ""


def send_reply_serialized(hwnd, rect, layout, target, final_reply, image_path=None, verify_out=None, lock_timeout=0.0):
    """进程内微信真实发送的统一串行包装（不改动 send_reply_instant 本体，兼容回归沙箱）。

    lock_timeout <= 0 时非阻塞尝试拿锁；>0 时最多等 lock_timeout 秒。
    返回 send_reply_instant 的结果；返回 None 表示未拿到发送锁、本次根本没执行发送。
    """
    if lock_timeout and lock_timeout > 0:
        got = WECHAT_SEND_LOCK.acquire(timeout=float(lock_timeout))
    else:
        got = WECHAT_SEND_LOCK.acquire(blocking=False)
    if not got:
        return None
    try:
        return send_reply_instant(
            hwnd, rect, layout, target, final_reply,
            image_path=image_path, verify_out=verify_out,
        )
    finally:
        WECHAT_SEND_LOCK.release()


def _noway_resolve_wechat_hwnd():
    try:
        found = get_wechat_hwnd()
        return found[0] if isinstance(found, tuple) else found
    except Exception:
        return 0


def _noway_clipboard_accessible():
    """只 OpenClipboard / CloseClipboard 探测剪贴板能否打开（绝不 EmptyClipboard，不改用户剪贴板）。"""
    try:
        if not user32.OpenClipboard(None):
            return False
        user32.CloseClipboard()
        return True
    except Exception:
        return True  # 探测异常时不硬拦，交回 send_reply_instant 原流程


def _noway_env_block_reason():
    """发送前零副作用环境预检：返回非空原因表示「环境暂不可发，暂存即可」，空串表示环境可尝试。"""
    try:
        if not desktop_interactive():
            return "锁屏/无可交互桌面"
    except Exception:
        pass
    hwnd = _noway_resolve_wechat_hwnd()
    if not hwnd:
        return "未找到微信窗口"
    try:
        if user32.IsIconic(hwnd):
            return "微信窗口最小化"
    except Exception:
        pass
    if not WECHAT_SEND_LOCK.acquire(blocking=False):
        return "发送锁被其他发送占用"
    try:
        if not _noway_clipboard_accessible():
            return "剪贴板被占用打不开"
    finally:
        WECHAT_SEND_LOCK.release()
    return ""


def _send_noway_reply(item, hwnd, rect, layout):
    """把一条 noway 回发结果发给微信。

    item 为队列条目：文本 `{"type": "text", "text": ..., "push": bool}` 或图片
    `{"type": "image", "image_path": ..., "delete_after_send": bool, "push": bool}`
    （兼容旧版纯字符串 = 文本）。

    - `push=true`（接管会话流：移交摘要/对方消息/我方回显/离开留痕）：
      无条件回发（目标见 `_noway_push_target`），**不消耗** NOWAY_AWAITING；
    - `push=false`（命令回执）：仅在有等待中的命令时回发，发完消耗计数。
    发图成功且 delete_after_send=true 时删除本地截图；发送失败重新入队。
    返回 True 表示真的发了消息；None 表示发送失败已重新入队（调用方退避后重试）；
    False 表示本条无需发送/已丢弃（调用方继续处理队列里的下一条）。
    """
    if isinstance(item, dict):
        image_path = str(item.get("image_path") or "").strip()
        text = str(item.get("text") or "").strip()
        # 仅截图目录里的照片（noway 标记）发送成功后删除；聊天图片/旧报文一律不删
        delete_after_send = bool(item.get("delete_after_send"))
        is_push = bool(item.get("push"))
    else:
        image_path = ""
        text = str(item or "").strip()
        delete_after_send = False
        is_push = False
    is_image = bool(image_path)
    if not is_image and not text:
        return False
    if is_push:
        # 接管会话流：不看也不扣等待计数（命令回执与接管流可交错到达）
        target = _noway_push_target()
        if not target:
            log(f"⚠️ [Noway] 接管会话流回发失败：没有可用目标，已丢弃: {(text[:60] if text else image_path)}")
            return False
    else:
        # 60s 内没等到结果就作废，防止把之后无关的推送（启动通知等）当成命令答复
        if NOWAY_AWAITING["n"] > 0 and time.time() - NOWAY_AWAITING["at"] > 60:
            NOWAY_AWAITING["n"] = 0
        if NOWAY_AWAITING["n"] <= 0:
            # 非命令答复（启动通知/定时告警），不回发微信
            return False
        target = NOWAY_LAST_TARGET["name"]
        if not target:
            return False
    if is_image:
        # 截图可能刚落盘/仍在写入：先短等文件大小稳定，避免拿到半成品后 PIL 打开失败
        _img_ready = _wait_image_file_ready(image_path)
        if not _img_ready:
            if not os.path.isfile(image_path):
                # 本机文件确实缺失，重试也不会出现：消费掉该条（命令回执释放等待计数），避免空转阻塞后续回复
                if not is_push:
                    NOWAY_AWAITING["n"] = max(0, NOWAY_AWAITING["n"] - 1)
                log(f"⚠️ [Noway] 照片回发失败：本机文件不存在 {image_path}（已放弃该条）")
                return False
            # 文件存在但大小一直未稳定（仍在写盘/异常）：继续尝试，send_reply_instant 内
            # safe_clipboard_copy_image 会带重试重新读图
            log(f"⚠️ [Noway] 照片文件尚不稳定，仍尝试发送: {image_path}")
    kind_label = "接管会话流" if is_push else "执行结果"
    if is_image:
        log(f"🤖 [Noway] 收到{kind_label}，回发【{target}】照片: {image_path}")
    else:
        log(f"🤖 [Noway] 收到{kind_label}，回发【{target}】: {text[:80]}")
    # 发送前先记下数据库游标；发送成功后用它核对实际入库的发出内容（抓只发出 v / 根本没发出）
    # 图片回发不走读库文本核对（期望文本为空，receiver.expect_outgoing 直接忽略）
    since_cursor = _db_capture_outgoing_cursor(target) if not is_image else None
    ok = False
    verify_out = {} if is_image else None
    _NOWAY_LAST_LOCK_MISS[0] = False
    try:
        if is_image:
            r = send_reply_serialized(hwnd, rect, layout, target, "", image_path=image_path, verify_out=verify_out, lock_timeout=30.0)
        else:
            r = send_reply_serialized(hwnd, rect, layout, target, text, lock_timeout=30.0)
        if r is None:
            _NOWAY_LAST_LOCK_MISS[0] = True
        else:
            ok = bool(r)
    except Exception as e:
        log(f"⚠️ [Noway] 回发微信异常: {e}")
    if ok and not is_image:
        _db_expect_outgoing(target, text, since_cursor)
    if not ok:
        # 本次未发出：不在此塞回公共队尾（避免被后来的消息插队乱序），也不立即 pause_noway。
        # 由后台 worker 独占持有本条按预算退避重试（_noway_handle_one_item）。
        log(f"⚠️ [Noway] 本次回发未成功，留待后台 worker 退避补发（不丢消息）: {(text[:60] if text else image_path)}")
        return None
    if not is_push:
        NOWAY_AWAITING["n"] = max(0, NOWAY_AWAITING["n"] - 1)
    # 截图照片：确认微信已发出成功后才删本地文件；发送失败在上面已重新入队，绝不提前删
    if is_image and delete_after_send:
        if verify_out is not None and verify_out.get("verified") is False:
            # 验收无法判定（图可能根本没发出，例如只粘贴了字面量 v）：保留唯一证据，
            # 供人工确认后重发或删除（2026-12-22 用户报障收到 V 时截图已被删掉）。
            log(f"⚠️ [Noway] 照片发送未验证，保留本地截图待人工确认: {image_path}")
        else:
            try:
                os.remove(image_path)
                log(f"🧹 [Noway] 照片已发送成功，删除本地截图: {image_path}")
            except FileNotFoundError:
                log(f"⚠️ [Noway] 照片已发送成功，但本地截图已不存在: {image_path}")
            except OSError as e:
                log(f"⚠️ [Noway] 照片已发送成功，但删除本地截图失败: {image_path} ({e})")
    return True


def drain_noway_replies(hwnd, rect, layout, max_items=20):
    """兼容保留的轻量泵：按顺序处理队列中当前可发的条目（每条只试一次，失败放回队首由后台 worker 接管）。

    主扫描已不再调用它（微信真实发送由后台 noway-reply-worker 线程独占执行），保留供外部/手动调用。
    """
    if time.time() < _NOWAY_REPLY_NEXT_TRY[0]:
        return False
    sent_any = False
    handled = 0
    deferred = []
    while handled < max_items:
        try:
            item = NOWAY_REPLY_QUEUE.get_nowait()
        except queue.Empty:
            break
        handled += 1
        res = _send_noway_reply(item, hwnd, rect, layout)
        if res is True:
            sent_any = True
        elif res is None:
            deferred.append(item)
            _NOWAY_REPLY_NEXT_TRY[0] = time.time() + 0.4
            break
        # False = 本条无需发送/已丢弃，继续下一条
    # 把暂退条目放回队首（恢复相对顺序），并尽快通知 worker 处理
    if deferred:
        with NOWAY_REPLY_QUEUE.mutex:
            for it in reversed(deferred):
                # get_nowait 未 task_done，unfinished_tasks 仍由原入队持有，这里只放回 deque 不重复计数
                NOWAY_REPLY_QUEUE.queue.appendleft(it)
            NOWAY_REPLY_QUEUE.not_empty.notify()
    if deferred:
        _NOWAY_WORKER_EVENT.set()
    return sent_any


def _noway_handle_one_item(item, sleep_fn=None, now_fn=None):
    """后台 worker 独占处理一条 noway 回发，直到发出 / 确认无需发 / 达到最终预算。

    独占持有本条期间绝不塞回公共队尾 → 后续消息天然排在它后面，FIFO 严格不乱序。
    - 环境阻塞（锁屏/剪贴板打不开/微信最小化/发送锁占用）：完全不调用 _send_noway_reply（零微信输入，
      杜绝锁屏时剪贴板 80 次×N 轮空转卡 34s），也不扣真实发送次数，每 1.5s 探测恢复后立即补发。
    - 真实发送失败：递增退避（2/4/8/16s，封顶 20s）；文本最多 8 次/10 分钟，图片 4 次/5 分钟。
      最终仍失败才放弃并触发 pause_noway 安全熔断（在后台线程执行，不卡主扫描）。
    sleep_fn / now_fn 可注入（测试用虚拟时钟零等待验证，生产用默认 time.sleep / time.monotonic）。
    """
    sleep_fn = sleep_fn or time.sleep
    now_fn = now_fn or time.monotonic
    is_image = bool(isinstance(item, dict) and str(item.get("image_path") or "").strip())
    is_push = bool(isinstance(item, dict) and item.get("push"))
    max_att = _NOWAY_IMG_MAX_ATTEMPTS if is_image else _NOWAY_TEXT_MAX_ATTEMPTS
    max_age = _NOWAY_IMG_MAX_AGE_SEC if is_image else _NOWAY_TEXT_MAX_AGE_SEC
    t0 = now_fn()
    first_attempt_at = None
    attempts = 0
    last_env_log = -999.0

    while True:
        env_reason = _noway_env_block_reason()
        if env_reason:
            now_t = now_fn()
            if now_t - t0 >= _NOWAY_TEXT_ENV_MAX_AGE_SEC:
                if not is_push:
                    NOWAY_AWAITING["n"] = max(0, NOWAY_AWAITING["n"] - 1)
                log(f"❌ [Noway] 环境不可用超过 {int(_NOWAY_TEXT_ENV_MAX_AGE_SEC)}s，放弃暂存回发（{env_reason}）: {str(item)[:80]}")
                return False
            if now_t - last_env_log >= 15.0:
                last_env_log = now_t
                log(f"⏸️ [Noway] 环境暂不可发送（{env_reason}），消息暂存后台待恢复补发（已暂存 {int(now_t - t0)}s，不占发送次数）")
            sleep_fn(1.5)
            continue

        hwnd = _noway_resolve_wechat_hwnd()
        if first_attempt_at is None:
            first_attempt_at = now_fn()
        attempts += 1
        _NOWAY_SEND_ACTIVE[0] = True
        try:
            res = _send_noway_reply(item, hwnd, None, None)
        except Exception as e:
            log(f"⚠️ [Noway] 后台回发 worker 发送异常: {e}")
            res = None
        finally:
            _NOWAY_SEND_ACTIVE[0] = False

        if res is True:
            return True
        if res is False:
            return False
        if _NOWAY_LAST_LOCK_MISS[0]:
            attempts -= 1
            sleep_fn(0.8)
            continue

        now_t = now_fn()
        real_age = now_t - (first_attempt_at if first_attempt_at is not None else t0)
        if attempts >= max_att or real_age >= max_age:
            if not is_push:
                NOWAY_AWAITING["n"] = max(0, NOWAY_AWAITING["n"] - 1)
            if is_image:
                log(f"❌ [Noway] 照片回发重试 {attempts} 次仍失败，已放弃（文件保留待人工核查: {item.get('image_path')}），暂停 noway")
            else:
                txt = item.get("text", "") if isinstance(item, dict) else str(item)
                log(f"❌ [Noway] 文本回发重试 {attempts} 次仍失败（累计 {int(real_age)}s），放弃并暂停 noway: {str(txt)[:60]}")
            pause_noway("回发微信重试耗尽")
            return False
        delay = min(20.0, 2.0 * (2 ** min(max(attempts - 1, 0), 3)))
        log(f"↻ [Noway] 回发第 {attempts} 次未成功，{delay:.0f}s 后后台重试（原地保序补发，不丢消息）")
        sleep_fn(delay)


def _noway_reply_worker_loop():
    """后台回发守护线程主循环：空闲时阻塞等队列（或 5s 超时自醒），不消耗 CPU。"""
    log("🚀 [Noway] 回发后台 worker 已启动（异步队列 + 环境暂存补发，主扫描不再同步发送）")
    while True:
        try:
            try:
                item = NOWAY_REPLY_QUEUE.get(timeout=5.0)
            except queue.Empty:
                continue
            try:
                _noway_handle_one_item(item)
            finally:
                try:
                    NOWAY_REPLY_QUEUE.task_done()
                except Exception:
                    pass
        except Exception as e:
            log(f"⚠️ [Noway] 回发 worker 循环异常（继续运行）: {e}")
            time.sleep(1.0)


def ensure_noway_reply_worker():
    """确保后台回发 worker 线程存活（幂等；线程意外退出会自动重建）。"""
    with _NOWAY_WORKER_GUARD:
        th = _NOWAY_REPLY_WORKER.get("th")
        if th is not None and th.is_alive():
            return True
        _NOWAY_REPLY_WORKER["th"] = None
        try:
            th = threading.Thread(target=_noway_reply_worker_loop, name="noway-reply-worker", daemon=True)
            th.start()
            _NOWAY_REPLY_WORKER["th"] = th
            return True
        except Exception as e:
            log(f"⚠️ [Noway] 启动回发 worker 失败: {e}")
            return False


def count_green_bubble_metrics(img, layout):
    """
    计算聊天视窗底部两个关键特征带的绿底像素分布：
    1. tot_green: 底部 220px 偏右侧整体绿底像素总数
    2. bot_green: 最贴近输入框的最后 80px 窄带右侧绿底像素数（最新发出气泡必定落入此区域）
    """
    if not img:
        return 0, 0
    try:
        W, H = img.size
        arr_v = np.array(img)
        chat_start_x = layout["chat_start_x"]
        input_h = layout["input_h"]
        
        # 区域 1: 底部 220px 整体监控区 (从 0.35 偏移起，严格锚定右侧我方气泡轨，杜绝对方发绿色表情包的干扰)
        y1_tot = max(0, int(H - input_h - 220))
        y2_tot = min(H, int(H - input_h + 10))
        x1_tot = int(chat_start_x + 0.35 * (W - chat_start_x))
        x2_tot = min(W, int(W - 10))
        
        patch_tot = arr_v[y1_tot:y2_tot, x1_tot:x2_tot]
        tot_green = 0
        if patch_tot.size > 0:
            pr = patch_tot[:, :, 0].astype(int)
            pg = patch_tot[:, :, 1].astype(int)
            pb = patch_tot[:, :, 2].astype(int)
            mask_tot = (pg > pr + 18) & (pg > pb + 18) & (pg > 45)
            tot_green = int(np.sum(mask_tot))
            
        # 区域 2: 贴底 80px 最新气泡锚定区 (只监控最下方刚长出的新气泡)
        y1_bot = max(0, int(H - input_h - 80))
        y2_bot = min(H, int(H - input_h))
        x1_bot = int(chat_start_x + 0.35 * (W - chat_start_x))
        x2_bot = min(W, int(W - 20))
        
        patch_bot = arr_v[y1_bot:y2_bot, x1_bot:x2_bot]
        bot_green = 0
        if patch_bot.size > 0:
            pr_b = patch_bot[:, :, 0].astype(int)
            pg_b = patch_bot[:, :, 1].astype(int)
            pb_b = patch_bot[:, :, 2].astype(int)
            mask_bot = (pg_b > pr_b + 18) & (pg_b > pb_b + 18) & (pg_b > 45)
            bot_green = int(np.sum(mask_bot))
            
        return tot_green, bot_green
    except Exception:
        return 0, 0

def verify_diff_bubble_success(img_pre, img_post, layout):
    """
    【严谨差分动态绿底增量闭环验收引擎（三态架构）】：
    返回值三态：
      True: 明确成功（差分检测到新长出的绿底气泡增量）
      False: 明确失败（画面清晰但确实未检测到新绿底增量，允许进入受控重试）
      "UNCERTAIN": 无法判定（截图异常、画面全黑或 DWM 离屏抓取受阻，安全熔断终止重试以防重复发送）
    """
    if not img_pre or not img_post:
        return "UNCERTAIN"
    try:
        arr_pre = np.array(img_pre)
        arr_post = np.array(img_post)
        if arr_pre.max() <= 10 or arr_post.max() <= 10:
            return "UNCERTAIN"
    except Exception:
        return "UNCERTAIN"

    pre_tot, pre_bot = count_green_bubble_metrics(img_pre, layout)
    post_tot, post_bot = count_green_bubble_metrics(img_post, layout)
    
    # 判定规则：满足底部高速增量特征即证明新气泡生成
    has_bottom_anchor_spawn = (post_bot >= 40 and (post_bot - pre_bot) >= 30)
    has_total_green_growth = ((post_tot - pre_tot) >= 50)
    
    if has_bottom_anchor_spawn or has_total_green_growth:
        return True

    # 兼容新会话/短会话（消息位于聊天区上方，底部 220px 仍为空白）与底部长绿气泡被顶出的场景：
    # 对比全聊天区右侧“发送前非绿、发送后变为微信绿底”的新增聚集像素块，绝不受旧气泡干扰
    try:
        if arr_pre.shape == arr_post.shape and arr_pre.ndim == 3:
            H, W = arr_post.shape[:2]
            chat_start_x = int(layout.get("chat_start_x", 320))
            header_h = int(layout.get("header_h", 70))
            input_h = int(layout.get("input_h", 140))
            y1 = max(0, header_h + 8)
            y2 = min(H, max(y1 + 1, H - input_h + 5))
            x1 = min(W - 1, max(0, int(chat_start_x + 0.35 * (W - chat_start_x))))
            x2 = min(W, max(x1 + 1, W - 10))
            p_pre = arr_pre[y1:y2, x1:x2]
            p_post = arr_post[y1:y2, x1:x2]
            if p_pre.size > 0 and p_post.size > 0:
                g_pre = (
                    (p_pre[:, :, 1].astype(int) > p_pre[:, :, 0].astype(int) + 18)
                    & (p_pre[:, :, 1].astype(int) > p_pre[:, :, 2].astype(int) + 18)
                    & (p_pre[:, :, 1].astype(int) > 45)
                )
                g_post = (
                    (p_post[:, :, 1].astype(int) > p_post[:, :, 0].astype(int) + 18)
                    & (p_post[:, :, 1].astype(int) > p_post[:, :, 2].astype(int) + 18)
                    & (p_post[:, :, 1].astype(int) > 45)
                )
                spawn_mask = g_post & (~g_pre)
                # 要求至少连续 5 行出现较宽的新绿底像素带且总量 >= 60，杜绝抗锯齿/噪点误判
                row_counts = np.sum(spawn_mask, axis=1)
                if int(np.sum(spawn_mask)) >= 60 and int(np.sum(row_counts >= 8)) >= 5:
                    return True
    except Exception:
        pass
    return False

def input_box_has_text(img, layout):
    """检查微信输入框区域内是否还有文字。

    用于区分「Enter 未生效（文字仍残留在输入框，可安全清空重试）」与
    「消息其实已发出但光栅差分验收漏判（输入框已空，绝不重发）」。
    注意排除微信输入框聚焦时自带的绿色光标/下划线，否则空输入框会被误判为有文字。
    """
    if img is None:
        return False
    try:
        arr = np.array(img.convert("RGB")) if not isinstance(img, np.ndarray) else img
        H, W = arr.shape[:2]
        chat_start_x = int(layout.get("chat_start_x", 320))
        input_h = int(layout.get("input_h", 140))
        x1 = max(0, chat_start_x + 24)
        x2 = max(x1 + 1, W - 110)
        y1 = max(0, H - input_h + 10)
        y2 = min(H, max(y1 + 1, H - input_h + int(input_h * 0.45)))
        sub = arr[y1:y2, x1:x2].astype(np.int16)
        if sub.size == 0:
            return False
        bg = np.median(sub.reshape(-1, 3), axis=0)
        dist = np.max(np.abs(sub - bg), axis=2)
        r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
        # 微信聚焦光标/下划线为绿色强调色，不属于输入文字墨迹
        green_ui = (g > r + 45) & (g > b + 20) & (g > 110)
        ink = (dist > 110) & ~green_ui
        return int(ink.sum()) >= 12
    except Exception:
        return False

def _compact_for_content_check(text):
    """内容核验用归一化：只保留文字/数字（含中文），去空白、标点、emoji 等一切符号。

    emoji 必须剔除：OCR 读不出 emoji 原字，常读成 @ / v / 方框等乱码。若把 emoji
    留在预期串里，「三   🌚🌚」这类表情消息会永远核对不符 → 后台/前台各重试 2 次
    后放弃、重新入队，表现就是表情消息刷屏几十次却一条都发不到微信（2026-12-20 报障）。
    剔除后预期「三🌚🌚」→「三」、OCR「三@@」→「三」，可正确判定一致；而真正的
    事故（Ctrl+V 丢修饰键只键入字面量 v）仍会被抓出（v ≠ 三），不放宽安全口径。
    """
    s = str(text or "").lower()
    return "".join(ch for ch in s if ch.isalnum())


def _ocr_input_box_text(img, layout, min_conf=0.55):
    """裁剪输入框区域并 OCR，返回归一化文本；ROI 无效返回 None（无法判定）。"""
    try:
        W, H = img.size
        chat_start_x = int(layout.get("chat_start_x", 320))
        input_h = int(layout.get("input_h", 140))
        x1 = max(0, chat_start_x + 24)
        x2 = min(W, max(x1 + 1, W - 110))
        y1 = max(0, H - input_h + 8)
        y2 = min(H, max(y1 + 1, H - input_h + int(input_h * 0.45)))
        if x2 - x1 < 20 or y2 - y1 < 10:
            return None
        roi = img.crop((x1, y1, x2, y2))
        roi = roi.resize((roi.width * 2, roi.height * 2), Image.Resampling.LANCZOS)
        got_parts = []
        for item in _ocr_engine_call(roi, ocr_engine_wide):
            try:
                t = str(item[1]).strip()
                sc = float(item[2])
            except Exception:
                continue
            if t and sc >= min_conf:
                got_parts.append(t)
        return _compact_for_content_check("".join(got_parts))
    except Exception:
        return None


def input_box_content_ok(img, layout, expected_text, strict_unreadable=True):
    """确认输入框里待发文字确实是预期回复，防止后台 Ctrl+V 丢修饰键只键入字面量 'v'。

    判定顺序：
    1) 输入框无墨迹（空白）→ True，粘贴是否生效交给调用方的 staged_ok 判定；
    2) 高置信 OCR 读到的文字匹配预期 → True；
    3) 框里有墨迹但高置信 OCR 什么都没读到 → 降阈值再读；仍读不出时：
       - 后台通道 strict_unreadable=True → False，转前台复核（绝不把无法确认的字符发出去）；
       - 前台通道 strict_unreadable=False → True（真实 keybd_event 不存在丢修饰键问题，
         读不出多为 OCR 对小字号/生僻字符失灵，避免正常消息反复失败、无限重试）；
    4) 整框只读到一个 ASCII 字母（典型丢修饰键残留的 'v'）→ False，不当作 OCR 容错放行
       （预期本身以该字母开头时除外，如回复「v我50」只读到前缀 v 属正常）。
    返回 False 时调用方会中止本次发送并切前台（前台会先清空残留再重粘）。
    """
    if img is None or not expected_text:
        return True
    try:
        exp_first = re.split(r"[\r\n]+", str(expected_text).strip())[0]
        # 2026-12-20 修复：多行回复（如 Noway 回发的「运行开关：开\n账号在跑…\n模拟女生对话：关」）
        # 粘贴进输入框后 OCR 读到的是全部行被拍平的连续文本，旧逻辑只拿第一行做预期导致
        # 永远核对不符、反复重试刷屏。现改为用「去掉换行的完整文本」做预期（归一化时
        # 换行与空格同样被剔除，单行消息行为不变）。
        exp_full = re.sub(r"[\r\n]+", "", str(expected_text).strip())
        exp = _compact_for_content_check(exp_full)
        if not exp:
            return True  # 纯符号/表情消息 OCR 无法核对，沿用放行

        got = _ocr_input_box_text(img, layout, min_conf=0.55)
        if got is None:
            return True  # ROI 尺寸不足等无法判定场景

        if not got:
            if not input_box_has_text(img, layout):
                return True  # 输入框确实是空的，不是粘贴成了错字
            got = _ocr_input_box_text(img, layout, min_conf=0.25) or ""
            if not got:
                if not strict_unreadable:
                    return True
                log(f"⚠️ [输入框内容核对不符] 输入框有文字但 OCR 无法识别（疑似粘贴异常），预期「{exp_first[:30]}」")
                return False

        # 整框只剩单个 ASCII 字母：典型的 Ctrl+V 丢修饰键残留（如只键入了 v）
        if len(got) == 1 and got.isascii() and got.isalpha() and len(exp) > 1 and not exp.startswith(got):
            log(f"⚠️ [输入框内容核对不符] 输入框只剩单个字符「{got}」（疑似 Ctrl 修饰丢失），预期「{exp_first[:30]}」")
            return False

        # 单字符读到预期首字符（如预期「v我50」只读到 v）：前台宽松放行；后台仍拒收转前台复核
        if len(got) == 1 and exp.startswith(got) and got != exp:
            if not strict_unreadable:
                return True
            log(f"⚠️ [输入框内容核对不符] 输入框只读到首字符「{got}」，后台不确认完整内容，转前台复核，预期「{exp_first[:30]}」")
            return False

        # 2026-12-20 收紧容错：原 `exp in got` / 半数匹配会接受「预期内容 + 多出的残留字符」
        # （如残留 v + 预期），现限制多出字符数量，并对纯文字消息的后台通道直接拒收 ASCII 字母残留。
        # 仅对含 emoji 的消息放宽：OCR 常把表情误读成 v/@ 等字母，避免表情消息反复失败刷屏。
        def _is_emoji_like(ch):
            o = ord(ch)
            return o >= 0x1F000 or 0x2600 <= o <= 0x27BF

        has_symbol = any(_is_emoji_like(ch) for ch in exp_first)
        extra_allow = (max(4, int(len(exp) * 0.5)) if has_symbol else (1 if strict_unreadable else 2))

        if got == exp:
            return True

        if got in exp:
            # OCR 只读到部分内容。多行长文本（如 Noway 状态汇报 7 行）会把输入框撑高，
            # 固定 input_h ROI 只能读到底部几行（2026-12-20 22:06 实测 7 行文本仅读到
            # 25/67 字符，旧规则「至少读一半」导致永远核对不符、反复重试刷屏）。
            # 投递前已执行「带验证清空」，框内内容必然只有本次粘贴的预期文本：
            # 只要读到的部分是预期的连续子串且 ≥6 字符即放行。若框内混入残留/错字
            # （如丢 Ctrl 的字面量 v），got 不再是 exp 子串，仍被后续规则拒收，安全口径不放宽。
            if len(got) >= min(6, len(exp)):
                return True

        if exp in got and len(got) - len(exp) <= extra_allow:
            # 预期正文已完整命中：多出的少量字符通常是 OCR 把标点（？/！）误识成 l/v 等字母
            # （如「二   ？」OCR 成「二l」），直接放行，避免误触发 1~3 秒后台清空/前台提权重试。
            # 真丢 Ctrl 修饰键时只会键入单个字母且不含预期正文，已被上面的单字母分支拦截。
            return True

        head = exp[:min(2, len(exp))]
        if (head and got.startswith(head)
                and len(got) >= max(len(head), int(len(exp) * 0.5))
                and len(got) <= len(exp) + extra_allow):
            return True

        # 容忍 OCR 个别错字，但要求命中字符至少占预期的 1/2 且长度不超过上限
        common = sum((Counter(got) & Counter(exp)).values())
        if (common * 2 >= len(got) and common >= int(len(exp) * 0.5)
                and len(got) <= len(exp) + extra_allow):
            return True

        log(f"⚠️ [输入框内容核对不符] 预期「{exp_first[:30]}」，实际读到「{got[:30]}」")
        return False
    except Exception:
        return True


def _input_box_ink_is_glyph_like(img, layout):
    """输入框墨迹更像「文字字形」还是「图片缩略图」。

    与 `input_box_has_text` 同一 ROI / 同一墨迹口径，同时看两点：
      · 颜色多样性：文字（含抗锯齿）量化到 32 级后通常 ≤6 种颜色，截图缩略图远不止；
      · 包围盒尺寸：一个字母只有十几~几十像素，图片缩略图必然铺开一大片。
    读不到画面时返回 True（保守：交给 OCR 判据，不因像素问题放过残留）。
    """
    try:
        arr = np.array(img.convert("RGB")) if not isinstance(img, np.ndarray) else img
        H, W = arr.shape[:2]
        chat_start_x = int(layout.get("chat_start_x", 320))
        input_h = int(layout.get("input_h", 140))
        x1 = max(0, chat_start_x + 24)
        x2 = max(x1 + 1, W - 110)
        y1 = max(0, H - input_h + 10)
        y2 = min(H, max(y1 + 1, H - input_h + int(input_h * 0.45)))
        sub = arr[y1:y2, x1:x2].astype(np.int16)
        if sub.size == 0:
            return True
        bg = np.median(sub.reshape(-1, 3), axis=0)
        dist = np.max(np.abs(sub - bg), axis=2)
        r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
        green_ui = (g > r + 45) & (g > b + 20) & (g > 110)
        ink = (dist > 110) & ~green_ui
        if int(ink.sum()) < 12:
            return True
        # 包围盒：字母是小小一块，图片缩略图铺开一大片（即使它恰好只有少量颜色）
        rows = np.where(ink.any(axis=1))[0]
        cols = np.where(ink.any(axis=0))[0]
        if rows.size and cols.size:
            bbox_h = int(rows[-1] - rows[0] + 1)
            bbox_w = int(cols[-1] - cols[0] + 1)
            if bbox_h > 40 or bbox_w > 80:
                return False
        uniq = set(map(tuple, (sub[ink].astype(np.int32) // 32).tolist()))
        return len(uniq) <= 6
    except Exception:
        return True


def _input_box_ascii_residue(img, layout):
    """照片粘贴后，判定输入框里是不是「丢 Ctrl 的字面量残留」（典型是单个 v）。

    背景（2026-12-22 用户报障「微信命令返回的不是截图，而是个 V」）：照片必须走
    剪贴板 + Ctrl+V；后台投递若丢失 Ctrl 修饰键只会键入字面量 v，而图片路径此前只做
    `input_box_has_text`（有墨迹即放行）→ 按 Enter 就把 v 发给好友，聊天区差分又因
    变化太小判 UNCERTAIN → 当作发送成功并删掉截图。

    判据（两条同时成立才判残留，宁可漏判也不误杀真实图片预览）：
      ① OCR 只读到 1~3 个 ASCII 字母；
      ② 墨迹是字形而非图片缩略图（颜色多样性，见 `_input_box_ink_is_glyph_like`）。
    返回读到的残留文本；判定不了（ROI 无效 / OCR 失败 / 像图片）返回空串。
    """
    try:
        got = _ocr_input_box_text(img, layout, min_conf=0.55) or ""
        if not (0 < len(got) <= 3 and got.isascii() and got.isalpha()):
            return ""
        if not _input_box_ink_is_glyph_like(img, layout):
            return ""
        return got
    except Exception:
        return ""


def _input_box_text_residue(img, layout, expected_text):
    """文字粘贴后检查是否只键入了丢 Ctrl 的字面量残留（典型单个 v）。

    复用 `_input_box_ascii_residue` 的 OCR + 墨迹形态判据，再与预期文本对齐：
    OCR 读到的是纯 `v` 串（丢 Ctrl 的 Ctrl+V 只会键入 v；其它字母可能是 OCR
    对中文/emoji 的误识，不据此清框）；且预期文本本身不以 v 开头、也不是极短
    ASCII 词（如回复就是「v」「vv」），才判为残留，避免误杀正常回复。
    返回残留串；正常或无法判定返回空串。
    """
    try:
        res = _input_box_ascii_residue(img, layout)
        if not res:
            return ""
        low = res.lower()
        if low.strip("v") != "":
            return ""
        exp = _compact_for_content_check(re.sub(r"[\r\n]+", "", str(expected_text or "").strip()))
        if exp and (exp.startswith(low) or (len(exp) <= 3 and low in exp)):
            return ""
        return res
    except Exception:
        return ""


def _input_box_roi(layout, W, H):
    """输入框判定 ROI（与 input_box_has_text 完全一致，单一实现点）。"""
    chat_start_x = int(layout.get("chat_start_x", 320))
    input_h = int(layout.get("input_h", 140))
    x1 = max(0, chat_start_x + 24)
    x2 = max(x1 + 1, W - 110)
    y1 = max(0, H - input_h + 10)
    y2 = min(H, max(y1 + 1, H - input_h + int(input_h * 0.45)))
    return x1, y1, x2, y2


def _input_box_content_px(img, layout):
    """输入框 ROI 内「非背景」像素量（阈值放宽到 30，含绿色边框/灰色线条）。

    为什么不用 input_box_has_text：图片预览是白底 + 浅灰线条 + 绿色边框，
    按「深色墨迹、排除绿色 UI」的口径**看不见**（实测图片预览被判为空），
    于是照片路径误判「粘贴未生效」而不按 Enter。这里只回答「框里有没有东西」：
    空输入框只剩闪烁光标（几十像素），图片预览是成千上万。读不到画面返回 None。
    """
    try:
        arr = np.array(img.convert("RGB")) if not isinstance(img, np.ndarray) else img
        H, W = arr.shape[:2]
        x1, y1, x2, y2 = _input_box_roi(layout, W, H)
        sub = arr[y1:y2, x1:x2].astype(np.int16)
        if sub.size == 0:
            return None
        bg = np.median(sub.reshape(-1, 3), axis=0)
        dist = np.max(np.abs(sub - bg), axis=2)
        return int((dist > 30).sum())
    except Exception:
        return None


def _input_box_diff_px(img_before, img_after, layout):
    """输入框 ROI 相对「粘贴前基线」的变化像素量：判断粘贴到底有没有落框。

    文字 / 图片预览都会产生大量变化；什么都没粘贴只剩光标闪烁（几十像素）。
    两帧尺寸不一致或读不到画面返回 None（无法判定，调用方按放行处理）。
    """
    try:
        a = np.array(img_before.convert("RGB")) if not isinstance(img_before, np.ndarray) else img_before
        b = np.array(img_after.convert("RGB")) if not isinstance(img_after, np.ndarray) else img_after
        if a.shape != b.shape:
            return None
        H, W = b.shape[:2]
        x1, y1, x2, y2 = _input_box_roi(layout, W, H)
        sa = a[y1:y2, x1:x2].astype(np.int16)
        sb = b[y1:y2, x1:x2].astype(np.int16)
        if sa.size == 0:
            return None
        diff = np.max(np.abs(sb - sa), axis=2)
        return int((diff > 30).sum())
    except Exception:
        return None


# 输入框图片预览的落框判据：实测空框 0~69px（闪烁光标）、字面量 v 约 88px、
# 真实图片预览 500px+（2026-12-22 实测 518px）；取 150 兼顾两者又留出余量。
PHOTO_STAGED_MIN_DELTA = 150
# 空框的内容像素上限（仅与 input_box_has_text 联合使用：v 只有 88px，单靠像素量
# 分不开 v 和光标。`_input_box_is_empty` = 内容像素低于此值 且 没有文字墨迹）。
PHOTO_BOX_EMPTY_PX = 120
PHOTO_MAX_ATTEMPTS = 3


def _input_box_is_empty(img, layout):
    """输入框是否真的为空：内容像素接近空框 **且** 没有文字墨迹。

    为什么两条都要：空框只剩闪烁光标约 0~69px；丢 Ctrl 键入的字面量 v 只有 ~88px
    （低于 120 的像素阈值）但 `input_box_has_text` 能看见它的深色字形；图片预览
    反过来——`input_box_has_text` 看不见（白底+浅灰+绿框），内容像素却是数百上千。
    """
    if img is None:
        return None
    px = _input_box_content_px(img, layout)
    if px is None:
        return None
    return px < PHOTO_BOX_EMPTY_PX and not input_box_has_text(img, layout)


def _input_box_has_residue(img, layout):
    """输入框是否有任何待发残留（文字 / 丢 Ctrl 字面量 v / 图片预览）。

    统一走 `_input_box_is_empty` 口径：文字路径以前只看 `input_box_has_text`，
    看不见输入框里遗留的图片预览（白底+浅灰+绿框，无深色墨迹）—— 漏清后粘贴
    文字会带着旧预览一起按 Enter 发出去。读不到画面时退回旧墨迹判据。
    """
    if img is None:
        return False
    empty = _input_box_is_empty(img, layout)
    if empty is not None:
        return empty is False
    return bool(input_box_has_text(img, layout)) or (_input_box_content_px(img, layout) or 0) >= PHOTO_STAGED_MIN_DELTA


def clear_input_box_images(hwnd, layout, max_backspaces=12, allow_foreground=False):
    """清空输入框里的**图片预览**（Ctrl+A + Backspace 清不掉图片项，实测残留）。

    做法：点输入框右侧空处把光标落到末尾 → 连续无修饰键 Backspace（与 Enter 同类，
    实测从不丢键）→ 每轮用 `_input_box_is_empty` 复验是否真的空了（同时覆盖图片预览
    与丢 Ctrl 键入的字面量 v）。
    默认纯后台 PostMessage 不抢前台焦点；allow_foreground=True 时后台清不掉会切前台
    用真实 keybd_event Backspace 兜底（仅在微信确为前台时发键，防串窗）。
    返回 True = 已确认清空。
    """
    def _empty(im):
        return _input_box_is_empty(im, layout) is True

    try:
        img, _, _ = grab_wechat_window(hwnd)
        if img is None:
            return False
        W, H = img.size
        post_click_client_point(hwnd, int(W - 140), int(H - 100))
        time.sleep(0.05)
        for _ in range(max_backspaces):
            img, _, _ = grab_wechat_window(hwnd)
            if img is None:
                return False
            if _empty(img):
                return True
            _post_key_message(hwnd, 0x08, hold=0.01, settle=0.03)  # Backspace
        img, _, _ = grab_wechat_window(hwnd)
        if _empty(img):
            return True
        if not allow_foreground:
            return False
        # 后台清不掉（焦点/预览项异常）：前台真实按键兜底
        activate_wechat(hwnd)
        time.sleep(0.05)
        if user32.GetForegroundWindow() != hwnd:
            return False
        post_click_client_point(hwnd, int(W - 140), int(H - 100))
        time.sleep(0.04)
        for _ in range(max_backspaces):
            img, _, _ = grab_wechat_window(hwnd)
            if img is None:
                return False
            if _empty(img):
                return True
            user32.keybd_event(0x08, 0, 0, 0)
            time.sleep(0.01)
            user32.keybd_event(0x08, 0, 0x0002, 0)
            time.sleep(0.04)
        img, _, _ = grab_wechat_window(hwnd)
        return _empty(img)
    except Exception:
        return False


def clear_input_box_residue(hwnd, layout, allow_foreground=False):
    """统一清空输入框任何残留（文字 / 丢 Ctrl 字面量 / 图片预览），返回 True=确认空。

    先用文字通道（Ctrl+A+Backspace，快）→ 仍有东西再走图片预览通道（点右侧 +
    连续无修饰键 Backspace，覆盖 Ctrl+A 清不掉的预览项）；两条都带 `_input_box_is_empty`
    复验。allow_foreground=True 时两次后台失败都会用前台真实按键兜底（带前台归属校验）。
    """
    try:
        img, _, _ = grab_wechat_window(hwnd)
        if img is None:
            return False
        if _input_box_is_empty(img, layout) is True:
            return True
        if input_box_has_text(img, layout):
            if clear_input_box_background(hwnd, layout):
                return True
            img, _, _ = grab_wechat_window(hwnd)
            if img is not None and _input_box_is_empty(img, layout) is True:
                return True
            if allow_foreground and clear_input_box_foreground(hwnd, layout):
                return True
        return clear_input_box_images(hwnd, layout, max_backspaces=30, allow_foreground=allow_foreground)
    except Exception:
        return False


def wait_photo_staged(hwnd, layout, img_pre, timeout=0.9, interval=0.08):
    """照片粘贴后轮询确认输入框真的出现了图片预览（后台/前台共用的唯一判据）。

    返回 (ok, img_stage, delta, residue, reason)：
      ok=True  → 预览已落框（与粘贴前基线的输入框像素差分 ≥ 阈值，且不是字面量残留）；
      ok=False → 超时仍无预览 / 抓到字面量残留 / 抓图失败，reason 为中文原因。

    为什么轮询：Qt 渲染缩略图偶发慢半拍，单次抓图会把已成功粘贴误判成失败、
    清掉重试，白烧一次尝试；轮询到预览出现为止（上限 timeout）。
    为什么同时看 OCR 残留：丢 Ctrl 时只键入字面量 v（差分约 88px < 阈值），
    OCR 读到 1~3 个 ASCII 字母且墨迹像字形即立刻判失败，不等超时。
    """
    deadline = time.monotonic() + timeout
    last_img = None
    last_delta = None
    last_residue = ""
    last_px = None
    while True:
        img, _, _ = grab_wechat_window(hwnd)
        if img is not None:
            last_img = img
            delta = _input_box_diff_px(img_pre, img, layout) if img_pre is not None else None
            last_delta = delta
            last_px = _input_box_content_px(img, layout)
            if delta is not None and delta >= PHOTO_STAGED_MIN_DELTA:
                # 变化量够大基本可确认是图片预览；再过一遍 OCR 防异常残留混入
                residue = _input_box_ascii_residue(img, layout)
                if residue:
                    return False, img, delta, residue, f"只有字面量「{residue}」"
                return True, img, delta, "", ""
            # 变化量低于阈值：可能是还没渲染出来，也可能是丢 Ctrl 的字面量残留
            residue = _input_box_ascii_residue(img, layout)
            if residue:
                return False, img, delta, residue, f"只有字面量「{residue}」"
            last_residue = ""
        if time.monotonic() >= deadline:
            break
        time.sleep(interval)
    if last_img is None:
        return False, None, last_delta, "", "抓图失败"
    if last_delta is None and last_px is not None and last_px >= PHOTO_STAGED_MIN_DELTA:
        # 帧尺寸不一致无法做差分的极少数场景，退回内容像素量判断
        return True, last_img, last_delta, "", ""
    return False, last_img, last_delta, last_residue, "没有出现图片预览"


CF_UNICODETEXT = 13
CF_DIB = 8
CF_HDROP = 15


def _init_clipboard_win32():
    """统一声明剪贴板相关 Win32 原型（幂等，供快照/还原/写图共用）。"""
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p
    kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
    kernel32.GlobalSize.restype = ctypes.c_size_t


def snapshot_clipboard(retries=10, delay=0.03):
    """发送前完整快照用户剪贴板：文本 / 图片(CF_DIB) / 复制文件(CF_HDROP)。

    原实现只用 pyperclip 取文本，快照不到图片/文件；发送后剪贴板被回复内容覆盖，
    用户原复制的图片或文件列表就永久丢失。返回 dict 或 None（获取失败）。
    """
    try:
        _init_clipboard_win32()
    except Exception:
        pass
    for i in range(retries):
        opened = False
        try:
            if not user32.OpenClipboard(None):
                raise RuntimeError("clipboard busy")
            opened = True
            if user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                h = user32.GetClipboardData(CF_UNICODETEXT)
                if h:
                    ptr = kernel32.GlobalLock(h)
                    if ptr:
                        try:
                            text = ctypes.wstring_at(ptr)
                        finally:
                            kernel32.GlobalUnlock(h)
                        return {"kind": "text", "text": text}
            if user32.IsClipboardFormatAvailable(CF_HDROP):
                h = user32.GetClipboardData(CF_HDROP)
                if h:
                    total = int(kernel32.GlobalSize(h))
                    ptr = kernel32.GlobalLock(h)
                    if ptr and total > 0:
                        try:
                            head = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32))
                            offset = int(head[0]) or 20
                            # 必须按 GlobalSize 读定长字节：string_at 无长度时遇 UTF-16 的 \x00 会截断
                            raw = ctypes.string_at(ctypes.c_void_p(int(ptr) + offset), max(0, total - offset))
                        finally:
                            kernel32.GlobalUnlock(h)
                        txt = raw.decode("utf-16-le", errors="ignore")
                        files = [p for p in txt.split("\x00") if p]
                        if files:
                            return {"kind": "files", "files": files}
            if user32.IsClipboardFormatAvailable(CF_DIB):
                h = user32.GetClipboardData(CF_DIB)
                if h:
                    size = int(kernel32.GlobalSize(h))
                    ptr = kernel32.GlobalLock(h)
                    if ptr and size > 0:
                        try:
                            data = ctypes.string_at(ptr, size)
                        finally:
                            kernel32.GlobalUnlock(h)
                        if data:
                            return {"kind": "dib", "data": data}
            return {"kind": "empty"}
        except Exception:
            if i < retries - 1:
                time.sleep(delay)
        finally:
            if opened:
                try:
                    user32.CloseClipboard()
                except Exception:
                    pass
    return None


def _write_clipboard_blob(fmt, data, retries=6, delay=0.03):
    """把一段 HGLOBAL 字节写回剪贴板指定格式（CF_DIB / CF_HDROP）。"""
    _init_clipboard_win32()
    for i in range(retries):
        opened = False
        h = None
        try:
            if not user32.OpenClipboard(None):
                raise RuntimeError("clipboard busy")
            opened = True
            user32.EmptyClipboard()
            h = kernel32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
            if not h:
                raise RuntimeError("GlobalAlloc failed")
            ptr = kernel32.GlobalLock(h)
            if not ptr:
                raise RuntimeError("GlobalLock failed")
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(h)
            if not user32.SetClipboardData(fmt, h):
                raise RuntimeError("SetClipboardData failed")
            h = None  # 所有权已交给系统
            return True
        except Exception:
            if h:
                kernel32.GlobalFree(h)
            if i < retries - 1:
                time.sleep(delay)
        finally:
            if opened:
                user32.CloseClipboard()
    return False


def restore_clipboard(snap, retries=4, delay=0.03):
    """按发送前快照把用户原剪贴板写回（文本 / 图片 / 文件列表）。"""
    if not snap:
        return
    kind = snap.get("kind")
    try:
        if kind == "text":
            text = snap.get("text") or ""
            if text:
                safe_clipboard_copy(text, retries=max(4, retries), delay=delay)
        elif kind == "dib":
            data = snap.get("data") or b""
            if data:
                _write_clipboard_blob(CF_DIB, data, retries=max(3, retries), delay=delay)
        elif kind == "files":
            paths = snap.get("files") or []
            if paths:
                blob = ("\x00".join(paths) + "\x00\x00").encode("utf-16-le")
                dropfiles = struct.pack("<IiiII", 20, 0, 0, 0, 1)  # pFiles / pt(8) / fNC=0 / fWide=1
                _write_clipboard_blob(CF_HDROP, dropfiles + blob, retries=max(3, retries), delay=delay)
    except Exception:
        pass


def safe_clipboard_copy(text, retries=80, delay=0.05):
    """带退避的剪贴板安全写入（唯一实现点）。

    为什么不再用 pyperclip：它内部固定 OpenClipboard(None)+SetClipboardData，
    失败只剩一个不透明异常。Windows 上剪贴板常被其它进程（截图/浏览器/杀软扫描）
    短暂独占，实测能连续受阻十几秒（日志「剪贴板写入受阻」），因此：
      · 直接走 Win32，错误信息带 GetLastError，能看出是占用还是分配失败；
      · 指数退避（0.05s 起、封顶 0.5s），总窗口约十余秒；
      · 数据格式用 CF_UNICODETEXT，与微信输入框兼容。
    成功 True；耗尽重试 False（调用方按原有流程重试/告警）。
    """
    _init_clipboard_win32()
    data = (text + "\0").encode("utf-16-le")
    last_err = ""
    for i in range(retries):
        opened = False
        h = None
        try:
            if not user32.OpenClipboard(None):
                raise RuntimeError(f"OpenClipboard 失败 err={ctypes.get_last_error()}")
            opened = True
            user32.EmptyClipboard()
            h = kernel32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
            if not h:
                raise RuntimeError("GlobalAlloc 失败")
            ptr = kernel32.GlobalLock(h)
            if not ptr:
                raise RuntimeError("GlobalLock 失败")
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(h)
            if not user32.SetClipboardData(CF_UNICODETEXT, h):
                raise RuntimeError(f"SetClipboardData 失败 err={ctypes.get_last_error()}")
            h = None  # 所有权已交给系统
            return True
        except Exception as e:
            last_err = str(e)
            if h:
                kernel32.GlobalFree(h)
            if i < retries - 1:
                time.sleep(min(delay * (1.0 + i * 0.1), 0.5))
        finally:
            if opened:
                try:
                    user32.CloseClipboard()
                except Exception:
                    pass
    log(f"⚠️ [剪贴板写入最终失败] {last_err}（已重试 {retries} 次）")
    return False

def _image_to_dib_bytes(image_path, max_side=1920):
    """把本地图片转成剪贴板 CF_DIB 所需的 BMP（去掉 14 字节文件头），供微信 Ctrl+V 发送照片。"""
    with Image.open(image_path) as src:
        im = src.convert("RGB")
    w, h = im.size
    if max(w, h) > max_side:
        ratio = max_side / float(max(w, h))
        im = im.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="BMP")
    raw = buf.getvalue()
    if len(raw) <= 14 or raw[:2] != b"BM":
        raise ValueError("BMP 编码失败")
    return raw[14:]


def _wait_image_file_ready(image_path, timeout=0.8, interval=0.06):
    """等待刚写入的截图/图片文件落盘完成（存在、非空、连续两次大小稳定）。

    noway 回调紧贴文件写盘到达时，直接打开可能读到半成品。这里最多等 timeout 秒，
    连续两次 size 相同且 >0 认为写入结束；超时返回 False（调用方再区分「真缺失」
    与「存在但损坏/未就绪」）。"""
    deadline = time.monotonic() + max(0.0, float(timeout))
    last_size = None
    while True:
        try:
            if os.path.isfile(image_path):
                size = int(os.path.getsize(image_path))
                if size > 0:
                    if last_size == size:
                        return True
                    last_size = size
        except OSError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)


def safe_clipboard_copy_image(image_path, retries=8, delay=0.12):
    """把图片以 CF_DIB 写入 Windows 剪贴板（带占用/读图重试），失败返回 False。

    2026-12-20 修复：原 retries=3/delay=0.05 全程仅 150ms——剪贴板被 Win+V 历史、
    杀软或截图工具短暂占用时必败，连烧 3 次后照片直接脱靶（当日日志 19 次「剪贴板
    写入受阻」）。现加长为 8 次 × 0.12s ≈ 1s 覆盖占用窗口，并把最终失败原因写入日志。
    2026-12-22 加固：读图/解码也放进重试循环，截图刚写盘或短暂被占用时不再一次失败
    就立刻回 False；文件不存在/为空/解码失败与剪贴板占用分别记录原因。"""
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    dib = None
    last_read_err = None
    last_clip_err = None
    for i in range(retries):
        if dib is None:
            try:
                if not os.path.isfile(image_path):
                    raise FileNotFoundError("图片文件不存在")
                if os.path.getsize(image_path) <= 0:
                    raise ValueError("图片文件为空")
                dib = _image_to_dib_bytes(image_path)
            except Exception as e:
                last_read_err = e
                if i < retries - 1:
                    time.sleep(delay)
                continue
        opened = False
        h = None
        try:
            if not user32.OpenClipboard(None):
                raise RuntimeError("剪贴板被占用")
            opened = True
            user32.EmptyClipboard()
            h = kernel32.GlobalAlloc(0x0042, len(dib))  # GMEM_MOVEABLE | GMEM_ZEROINIT
            if not h:
                raise RuntimeError("GlobalAlloc 失败")
            ptr = kernel32.GlobalLock(h)
            if not ptr:
                raise RuntimeError("GlobalLock 失败")
            try:
                ctypes.memmove(ptr, dib, len(dib))
            finally:
                kernel32.GlobalUnlock(h)
            if not user32.SetClipboardData(8, h):  # CF_DIB = 8
                raise RuntimeError("SetClipboardData 失败")
            h = None  # 所有权已交给系统
            return True
        except Exception as e:
            last_clip_err = e
            if h:
                kernel32.GlobalFree(h)
            if i < retries - 1:
                time.sleep(delay)
        finally:
            if opened:
                user32.CloseClipboard()
    if dib is None:
        log(f"⚠️ [照片读取失败] {image_path}: {last_read_err}")
    else:
        log(f"⚠️ [剪贴板写图失败] 重试 {retries} 次仍未成功: {last_clip_err}")
    return False


def verify_chat_area_changed(img_pre, img_post, layout):
    """照片发送验收：聊天区（排除顶栏与输入框）出现显著、成块的新像素才认为新图片气泡已渲染。

    三态返回：
      True       明确出现新图片气泡（变化成块、面积足够）；
      False      画面清晰但几乎无变化（大概率未发出，允许受控重试）；
      "UNCERTAIN" 抓图异常或变化不足以确认（小图缩略图/动画/滚动），调用方应按已发出处理
                  并终止重试，避免实际已发出时重复发图。
    """
    try:
        if img_pre is None or img_post is None:
            return "UNCERTAIN"
        a = np.array(img_pre)
        b = np.array(img_post)
        if a.shape != b.shape or a.ndim != 3:
            return "UNCERTAIN"
        H, W = b.shape[:2]
        x1 = min(W - 1, max(0, int(layout.get("chat_start_x", 320)) + 5))
        y1 = min(H - 1, max(0, int(layout.get("header_h", 70)) + 5))
        y2 = max(y1, min(H, int(H - layout.get("input_h", 140))))
        x2 = max(x1, W - 5)
        if x2 <= x1 or y2 <= y1:
            return "UNCERTAIN"
        pre_slice = a[y1:y2, x1:x2].astype(np.int16)
        post_slice = b[y1:y2, x1:x2].astype(np.int16)
        diff = np.max(np.abs(pre_slice - post_slice), axis=2)
        mask = diff > 30
        changed = int(mask.sum())
        if changed < 300:
            return False  # 几乎无变化：大概率未发出
        if changed >= 800:
            ys, xs = np.where(mask)
            bh = int(ys.max() - ys.min() + 1)
            bw = int(xs.max() - xs.min() + 1)
            density = changed / float(max(1, bw * bh))
            # 新图片气泡：变化成块（尺寸够大、非零散噪点/滚动条细线/光标闪烁）
            if bw >= 50 and bh >= 40 and density >= 0.15:
                return True
            # 2026-12-22 加固：浅色/白底线稿类图片主体与聊天背景几乎同色，只有绿色边框 +
            # 细线变化（实测验证图 231x301 仅 3002px 变化、density=0.04），旧密度判据会把
            # 已发出的照片判成 UNCERTAIN 导致保留截图/误告警。我方图片气泡必有微信绿描边，
            # 用「新增绿像素 ≥150 且变化范围成块」兜底确认。
            pg_pre = (pre_slice[:, :, 1] > pre_slice[:, :, 0] + 18) & (
                pre_slice[:, :, 1] > pre_slice[:, :, 2] + 18
            ) & (pre_slice[:, :, 1] > 45)
            pg_post = (post_slice[:, :, 1] > post_slice[:, :, 0] + 18) & (
                post_slice[:, :, 1] > post_slice[:, :, 2] + 18
            ) & (post_slice[:, :, 1] > 45)
            new_green = int(np.sum(pg_post & (~pg_pre)))
            if new_green >= 150 and bw >= 50 and bh >= 40:
                return True
        return "UNCERTAIN"  # 有变化但不足以确认：不贸然重发
    except Exception:
        return "UNCERTAIN"


def _send_reply_instant_impl(hwnd, rect, layout, target, final_reply, image_path=None, verify_out=None):
    """
    稳健消息直达引擎（遮挡/浏览器全屏/微信后台也能发，0 弹窗 0 物理鼠标移动）：
    1. 任何操作前先记住用户原前台窗口，确保发送后能完整还原
    2. 预检当前顶栏目标并智能纠偏
    3. 第 1 次尝试：后台消息直达（PostMessage 输入框点击 + 附加键盘状态投递 Ctrl+V + PostMessage Enter），
       完全不依赖微信在前台/可见；文字粘贴后先回读输入框确认已入框再按 Enter
    4. 第 2 次尝试：后台未成功时自动前台提权兜底（activate_wechat + keybd_event + 前台强校验）
    5. 每次注入后平稳切回用户原窗口并复验
    6. 动态差分闭环验收：文字看绿底气泡增量/输入框清空，照片看聊天区像素变化
    verify_out：可选 dict，发送结束时写入 {"verified": bool}（照片验收 UNCERTAIN
    时为 False）——调用方据此决定是否保留本地截图。
    """
    # 用户原本前台窗口必须在任何点击/最小化还原之前记录，否则后台纠偏把微信提到前台后
    # 会把微信误当成"用户原窗口"，导致发送完无法把焦点还给浏览器/其他应用。
    user_orig_hwnd = user32.GetForegroundWindow()
    _touch_wechat_activity()  # 有真实外发：输入框探针让路

    # --- 发送前核验 (Pre-Flight Verification) ---
    # 微信最小化时 GetWindowRect 只剩 199x34 占位图，必须先还原，否则顶栏 OCR 为空会被误判成“非目标”
    if user32.IsIconic(hwnd):
        log("⚠️ [窗口最小化] 检测到微信已最小化，正在自动还原窗口后继续发送...")
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        for _ in range(15):
            time.sleep(0.1)
            if not user32.IsIconic(hwnd):
                break
        time.sleep(0.25)
    # 窗口若仍大部处于屏幕外（如绕过外层包装直接调用），PrintWindow 会抓旧帧 → 先强制召回屏幕内并重绘
    try:
        r_chk = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(r_chk)):
            w_c, h_c = max(1, r_chk.right - r_chk.left), max(1, r_chk.bottom - r_chk.top)
            vx_c, vy_c = int(user32.GetSystemMetrics(76)), int(user32.GetSystemMetrics(77))
            vw_c = int(user32.GetSystemMetrics(78)) or int(user32.GetSystemMetrics(0))
            vh_c = int(user32.GetSystemMetrics(79)) or int(user32.GetSystemMetrics(1))
            vis_c = max(0, min(r_chk.right, vx_c + vw_c) - max(r_chk.left, vx_c)) * max(0, min(r_chk.bottom, vy_c + vh_c) - max(r_chk.top, vy_c))
            if vis_c < int(0.35 * w_c * h_c):
                nx_c = max(vx_c, min(int(r_chk.left), vx_c + vw_c - w_c))
                ny_c = max(vy_c, min(int(r_chk.top), vy_c + vh_c - h_c))
                user32.SetWindowPos(hwnd, 0, nx_c, ny_c, 0, 0, 0x0001 | 0x0004 | 0x0010)
                user32.InvalidateRect(hwnd, None, True)
                user32.UpdateWindow(hwnd)
                time.sleep(0.45)
    except Exception:
        pass

    img_now, cur_rect, cur_scale = grab_wechat_window(hwnd)
    if not img_now or img_now.size[0] < 300 or img_now.size[1] < 200:
        log(f"⚠️ [发送前核验失败] 无法获取完整微信画面（窗口可能仍处于最小化状态），终止发送防误触。")
        restore_user_foreground(user_orig_hwnd, hwnd)
        return False

    cur_W, cur_H = img_now.size
    cur_layout = compute_wechat_layout(cur_W, cur_H, img_now)
    cur_rois = get_wechat_roi_boxes(cur_layout)
    # 首轮尝试直接复用发送前核验刚抓的画面作为基线，省掉一次整窗抓图（约 50~100ms）
    preflight_img = img_now

    # 阶段 1（95%+ 极速路径）：顶栏标题核验。空结果绝不当作「不在目标会话」立即走侧栏重定向——
    # 离屏移回/重绘慢/VLM 瞬态漏字都会给假空；最多重抓重试 3 次（绕开任何缓存）确认后再判偏离。
    cur_title = ""
    for hdr_try in range(3):
        if hdr_try == 0:
            res_hdr_now = get_header_ocr_cached(img_now, cur_layout)
        else:
            time.sleep(0.45)
            fresh_img, _, _ = grab_wechat_window(hwnd)
            if fresh_img and fresh_img.size[0] >= 300 and fresh_img.size[1] >= 200:
                img_now = fresh_img
                cur_W, cur_H = img_now.size
                cur_layout = compute_wechat_layout(cur_W, cur_H, img_now)
                preflight_img = img_now
            res_hdr_now = ocr_header(img_now, cur_layout)
        cur_title = extract_active_chat_title(res_hdr_now, cur_layout)
        if cur_title:
            break
    is_right_target = _header_title_matches(cur_title, [target])[0] if cur_title else False

    # 阶段 2（仅当顶栏不是目标好友时，按需补跑左侧会话列表 ROI 重定向纠偏）
    if not is_right_target:
        log(f"⚠️ [发送前纠偏] 检测到窗口偏离（当前为【{cur_title or '顶栏未识别到标题'}】），正在重定向锁定【{target}】...")

        def _locate_target_y(img_use, layout_use):
            res_sb = ocr_sidebar(img_use, layout_use)
            sw_u = layout_use["sidebar_w"]
            csx_u = layout_use["chat_start_x"]
            for b, txt, sc in res_sb:
                cx = (b[0][0] + b[1][0]) / 2.0
                cy = (b[0][1] + b[2][1]) / 2.0
                if sw_u <= cx <= csx_u and (layout_use["header_h"] + 5) <= cy <= (img_use.size[1] - 20):
                    if is_name_matched_strict(txt.strip(), [target])[0]:
                        return cy, len(res_sb or [])
            return None, len(res_sb or [])

        sidebar_w = cur_layout["sidebar_w"]
        chat_start_x = cur_layout["chat_start_x"]
        found_cand_y, sb_count = _locate_target_y(img_now, cur_layout)
        if found_cand_y is None and sb_count == 0:
            # 侧栏 OCR 整趟空结果时重抓再试一次，排除半渲染帧直接判「未定位到目标」
            time.sleep(0.4)
            fresh_sb, _, _ = grab_wechat_window(hwnd)
            if fresh_sb and fresh_sb.size[0] >= 300:
                img_now = fresh_sb
                cur_W, cur_H = img_now.size
                cur_layout = compute_wechat_layout(cur_W, cur_H, img_now)
                preflight_img = img_now
                sidebar_w = cur_layout["sidebar_w"]
                chat_start_x = cur_layout["chat_start_x"]
                found_cand_y, _ = _locate_target_y(img_now, cur_layout)

        if found_cand_y is not None:
            click_x = int(sidebar_w + 0.45 * (chat_start_x - sidebar_w))
            post_click_client_point(hwnd, click_x, int(found_cand_y))
            _invalidate_header_ocr_cache()  # 切会话后旧顶栏像素缓存作废
            time.sleep(0.45)  # 等待 Qt 完成右侧视窗切换渲染
            # 🔥 纠偏后二次核验：重新抓图仅裁切顶栏 ROI 复核，绝不盲信点击一定生效（防串发红线）；
            # 偶发首帧未刷新或 OCR 空结果再重抓复核 2 次，避免好端端的纠偏被瞬态误判打断。
            chk_title = ""
            img_chk = None
            chk_W, chk_H, chk_layout = cur_W, cur_H, cur_layout
            for chk_try in range(3):
                if chk_try > 0:
                    time.sleep(0.5)
                fresh_c, _, _ = grab_wechat_window(hwnd)
                if fresh_c:
                    img_chk = fresh_c
                if not img_chk:
                    break
                chk_W, chk_H = img_chk.size
                chk_layout = compute_wechat_layout(chk_W, chk_H, img_chk)
                res_hdr = get_header_ocr_cached(img_chk, chk_layout) if chk_try == 0 else ocr_header(img_chk, chk_layout)
                chk_title = extract_active_chat_title(res_hdr, chk_layout)
                if chk_title and _header_title_matches(chk_title, [target])[0]:
                    break
            if not img_chk:
                log(f"🚫 [安全熔断] 纠偏后无法抓图复核顶栏，放弃本次发送防串发！")
                restore_user_foreground(user_orig_hwnd, hwnd)
                return False
            if not (chk_title and _header_title_matches(chk_title, [target])[0]):
                log(f"🚫 [安全熔断] 纠偏后顶栏仍为【{chk_title or '非目标'}】，点击未生效，放弃本次发送防串发！")
                restore_user_foreground(user_orig_hwnd, hwnd)
                return False
            cur_W, cur_H, cur_layout = chk_W, chk_H, chk_layout
            preflight_img = img_chk
            log(f"🎯 [后台静默纠偏] 已重新切入【{target}】聊天视窗（顶栏复核通过）")
        else:
            log(f"🚫 [安全熔断] 未在列表中定位到目标【{target}】，放弃本次发送以防串发！")
            restore_user_foreground(user_orig_hwnd, hwnd)
            return False

    if image_path:
        log(f"📤 正在发送照片给【{target}】: {image_path}")
    else:
        log(f"📤 正在回复【{target}】: {final_reply}")

    # 剪贴板完整快照保护（文本/图片/文件；原实现只快照文本，非文本会被发送覆盖丢失）
    clip_snap = snapshot_clipboard()

    send_success = False
    send_unverified = False
    success_mode = ""
    max_attempts = PHOTO_MAX_ATTEMPTS
    verify_snap = _db_capture_outgoing_snap(target)

    for attempt in range(1, max_attempts + 1):
        # 第 2 次起先查库：上一轮若其实已发出只是像素未确认，直接判成功返回，绝不重复补发。
        if attempt > 1 and verify_snap is not None:
            early_db = _db_sync_verify(target, "image" if image_path else "text", final_reply, verify_snap, timeout=0.5)
            if early_db.get("status") == "ok":
                send_success = True
                send_unverified = False
                success_mode = "background"
                log(f"✅ [读库验收通过] 重试前已确认上一轮已入库，无需补发【{target}】(local_id={early_db.get('entry', {}).get('local_id')})")
                break
        # 单行纯文字第 1 次走 WM_CHAR 后台直达（不用剪贴板，零丢 Ctrl 风险）；
        # 多行文字与照片直接走前台 keybd_event Ctrl+V——后台 PostMessage 的 Ctrl+V 实测会丢 Ctrl
        # 把字面量 V 发出去（local_id=138/144/147 实证），前台真实键盘状态则 100% 粘贴成功。
        use_wmchar = (not image_path) and ("\n" not in str(final_reply))
        desktop_ok = desktop_interactive()
        use_foreground = desktop_ok and (attempt > 1 or not use_wmchar)
        if attempt > 1 and not desktop_ok:
            log(f"⚠️ [锁屏/无可交互桌面] 第 {attempt} 次尝试跳过前台提权（SetForegroundWindow 必然失败），只走后台通道")
        pre_send_box_px = None

        # 1. 剪贴板安全写入（文本或照片）
        if image_path:
            # 用函数默认 8 次×0.12s≈1s 覆盖剪贴板占用/截图刚写盘；旧调用硬覆盖成 3×0.05=150ms
            clip_ok = safe_clipboard_copy_image(image_path)
        else:
            clip_ok = safe_clipboard_copy(final_reply)
        if not clip_ok:
            log(f"⚠️ [剪贴板写入受阻(尝试 {attempt}/{max_attempts})] 系统剪贴板被占用或照片无效，稍后重试...")
            time.sleep(0.05)
            continue
        time.sleep(0.02)

        # 2. 发送前基线图像抓取 (用于差分验收；PrintWindow 不受其他窗口遮挡影响)
        #    首轮复用 preflight_img（刚抓过且布局一致），仅后续尝试重抓，省一次整窗截图。
        if attempt == 1 and preflight_img is not None:
            img_pre = preflight_img
        else:
            img_pre, _, _ = grab_wechat_window(hwnd)
        if not img_pre or img_pre.size[0] < 300 or img_pre.size[1] < 200:
            log(f"⚠️ [发送前抓图失败(尝试 {attempt}/{max_attempts})] 无法获取完整微信画面，跳过本次尝试...")
            time.sleep(0.08)
            continue

        # 根据校准后的 chat_start_x 与 input_h 计算输入框安全中心，避开底部图标栏与顶部分割线
        input_safe_y = int(cur_H - cur_layout["input_h"] * 0.55)
        input_safe_x = int(cur_layout["chat_start_x"] + 0.40 * (cur_W - cur_layout["chat_start_x"]))
        staged_ok = False
        # 发送前若输入框已有残留（文字/丢 Ctrl 字面量 v/图片预览）必须先清空，否则本次粘贴会叠加：
        # 统一用 `_input_box_has_residue`（文字+图片预览都看得见）；文字路径以前只看墨迹，
        # 残留图片预览对墨迹口径不可见，会带着旧预览一起 Enter 发出去。
        had_residue = _input_box_has_residue(img_pre, cur_layout)

        if not use_foreground:
            # 3A. 后台通道：不激活微信、不抢物理键盘，遮挡/浏览器全屏/离屏均可投递
            post_click_client_point(hwnd, input_safe_x, input_safe_y)
            time.sleep(0.025)

            # 2026-12-20 22:36 提速：仅当像素检测发现残留时才执行「带验证清空」。
            # 无残留（常见情形）时整段跳过，省 ~250ms 的全选删除+抓图验证。
            # 清空函数自带验证：确认真清空才继续，清不干净转前台兜底；万一极淡残留
            # 漏检叠加进消息，读库核对会事后发现（当前验收策略以读库为准）。
            if had_residue:
                cleared_ok = clear_input_box_residue(hwnd, cur_layout, allow_foreground=False)
                if not cleared_ok:
                    log(f"⚠️ [后台清空残留失败(尝试 {attempt}/{max_attempts})] 输入框清空后仍非空，切换前台提权兜底重试...")
                    restore_user_foreground(user_orig_hwnd, hwnd)
                    time.sleep(0.05)
                    continue

            # 照片落框判据的基线：点击聚焦/清空后再抓一帧，避免把聚焦光标/边框变化算进粘贴差分
            stage_base = img_pre
            if image_path:
                _stage_base_img, _, _ = grab_wechat_window(hwnd)
                if _stage_base_img is not None and _stage_base_img.size == img_pre.size:
                    stage_base = _stage_base_img

            # 后台投递（两条通道，内容核对失败自动换通道，仍不行才切前台兜底）：
            #   通道 1（仅纯文字单行消息）：WM_CHAR 逐字符直接注入——完全绕开剪贴板与 Ctrl
            #     修饰键，从机制上消灭「丢 Ctrl 只键入字面量 v」整类高频故障；
            #   通道 2：剪贴板 + Ctrl+V（多行文本 / 照片必需，也作为 WM_CHAR 未生效的兜底）。
            bg_ok = False
            # 非锁屏可交互桌面下只走 WM_CHAR，不再用后台 Ctrl+V 兜底（失败交给下一轮前台 keybd_event）
            for bg_try in ((1,) if (use_wmchar or not desktop_ok) else ()):
                if bg_try == 1 and use_wmchar:
                    if not _inject_text_wmchar(hwnd, str(final_reply)):
                        cleared_inj = clear_input_box_residue(hwnd, cur_layout, allow_foreground=False)
                        if cleared_inj:
                            log(f"⚠️ [后台文字注入投递失败(尝试 {attempt}/{max_attempts})] 已清空注入残留，换 Ctrl+V 通道兜底...")
                            continue
                        log(f"⚠️ [后台文字注入投递失败(尝试 {attempt}/{max_attempts})] 清理注入残留未确认，放弃本次粘贴转前台兜底...")
                        break
                else:
                    paste_ok = _post_ctrl_key_message(hwnd, 0x56, hold=0.02, settle=0.08)  # Ctrl+V（2026-12-20 提速：同步投递已保证处理完成，压缩等待）
                    if not paste_ok:
                        log(f"⚠️ [后台粘贴投递失败(尝试 {attempt}/{max_attempts})] 登录/输入队列未接收，切换前台提权兜底重试...")
                        break
                # 文字必须先确认已经进入输入框，再按 Enter；否则空输入框按 Enter 会被误当成“已发出”。
                # 照片粘贴后先确认输入框出现图片预览（缩略图墨迹）再按 Enter。
                if image_path:
                    # ★照片专用落框判据（2026-12-22 用户报障「收到的是 V 不是截图」）：
                    #   图片预览是白底 + 浅灰线条 + 绿色边框，`input_box_has_text` 的
                    #   「深色墨迹、排除绿色 UI」口径**根本看不见它**（实测预览在框里却被判为空）；
                    #   反过来丢 Ctrl 的字面量 v 又能被它当成墨迹放行 → 按 Enter 把 v 发出去。
                    #   所以照片走 wait_photo_staged 轮询：输入框差分确认预览落框 + OCR 残留检测。
                    staged, img_stage, delta, _residue, reason = wait_photo_staged(hwnd, cur_layout, stage_base)
                    if not staged:
                        log(f"⚠️ [照片粘贴异常(尝试 {attempt}/{max_attempts})] 输入框{reason}（变化 {delta}px，疑似 Ctrl 修饰键丢失或粘贴未生效）→ 清空后切前台提权重试...")
                        cleared = clear_input_box_residue(hwnd, cur_layout, allow_foreground=False)
                        log(f"🧹 [照片粘贴异常] 清空输入框残留：{'已清空' if cleared else '未能确认清空'}")
                        break
                else:
                    img_stage, _, _ = grab_wechat_window(hwnd)
                    staged_ok = bool(img_stage and input_box_has_text(img_stage, cur_layout))
                    if not staged_ok:
                        if bg_try == 1 and use_wmchar:
                            log(f"⚠️ [后台文字注入未生效(尝试 {attempt}/{max_attempts})] 输入框无墨迹，清空后换 Ctrl+V 通道兜底...")
                            continue
                        log(f"⚠️ [后台粘贴未生效(尝试 {attempt}/{max_attempts})] 输入框未出现待发文字，切换前台提权兜底重试...")
                        break
                    if bg_try == 2 or not use_wmchar:
                        # 后台 Ctrl+V 丢 Ctrl 时只键入字面量 v：墨迹存在但 OCR 只读到 v 串 → 绝不 Enter。
                        # 注意多行文本首次就走 Ctrl+V（bg_try=1），所以条件是「走 Ctrl+V 通道」而非仅 bg_try==2。
                        txt_res = _input_box_text_residue(img_stage, cur_layout, final_reply)
                        if txt_res:
                            log(f"⚠️ [后台粘贴疑似丢 Ctrl(尝试 {attempt}/{max_attempts})] 输入框只出现字面量「{txt_res}」→ 清空后切前台提权重试...")
                            clear_input_box_residue(hwnd, cur_layout, allow_foreground=False)
                            break
                # 2026-12-20 22:15 按用户要求：取消发送前 OCR 内容核对（input_box_content_ok），
                # 墨迹已入框即投递；实际发出内容以读库核对（_db_expect_outgoing）为准。
                # 残留防线由投递前「带验证清空」承担（像素级确认框内为空才粘贴）。
                bg_ok = True
                break
            if not bg_ok:
                restore_user_foreground(user_orig_hwnd, hwnd)
                time.sleep(0.05)
                continue
            if image_path and img_stage is not None:
                pre_send_box_px = _input_box_content_px(img_stage, cur_layout)

            enter_ok = _post_key_message(hwnd, 0x0D, hold=0.025, settle=0.0)  # Enter 发送
            if not enter_ok:
                log(f"⚠️ [后台 Enter 投递失败(尝试 {attempt}/{max_attempts})] 切换前台提权兜底重试...")
                restore_user_foreground(user_orig_hwnd, hwnd)
                time.sleep(0.05)
                continue
            time.sleep(0.03)
            # 4A. 平稳恢复用户原本前台窗口（后台点击若触发 Qt 瞬时抢焦点也在此还原）
            restore_user_foreground(user_orig_hwnd, hwnd)
        else:
            # 3B. 前台兜底通道：仅当后台投递失败时启用，激活前强校验防串窗
            # Windows 前台锁会让 SetForegroundWindow 静默失败：多试几次并拉开间隔，
            # 仍失败才熔断（错误信息区分「没抢到」与「桌面根本没有前台窗口」）。
            got_fg = False
            for fg_try in range(3):
                activate_wechat(hwnd)
                time.sleep(0.05 + 0.05 * fg_try)
                if user32.GetForegroundWindow() == hwnd:
                    got_fg = True
                    break
            cur_fore = user32.GetForegroundWindow()

            # 🔥 关键安全红线：击键前强校验前台窗口！
            if not got_fg or cur_fore != hwnd:
                hint = ("桌面当前没有前台窗口（锁屏 / 安全桌面 / 远程会话断开？）"
                        if not cur_fore else f"当前前台是 HWND={cur_fore}")
                log(f"🚫 [安全熔断(尝试 {attempt}/{max_attempts})] 微信窗口未夺取到前台焦点（{hint}），坚决终止按键模拟防串窗！")
                restore_user_foreground(user_orig_hwnd, hwnd)
                time.sleep(0.15)
                continue

            # 点击输入框聚焦 (0 物理鼠标移动)
            post_click_client_point(hwnd, input_safe_x, input_safe_y)
            time.sleep(0.03)

            # 二次复验前台归属：离屏/遮挡下 Qt 偶发未保持激活，先补一次激活再复验，仍不行才熔断
            if user32.GetForegroundWindow() != hwnd:
                time.sleep(0.08)
                activate_wechat(hwnd)
                time.sleep(0.05)
                post_click_client_point(hwnd, input_safe_x, input_safe_y)
                time.sleep(0.04)
            if user32.GetForegroundWindow() != hwnd:
                log(f"🚫 [安全熔断(尝试 {attempt}/{max_attempts})] 点击输入框后焦点仍不在微信（当前前台 HWND={user32.GetForegroundWindow()}），终止击键！")
                restore_user_foreground(user_orig_hwnd, hwnd)
                continue

            # 重试前先清空输入框残留（上一次 Enter 未生效/后台粘贴只键入 v 时，内容还留在框里，
            # 直接再粘一次会变成重复叠加，如「？？？」变成「？？？？？？」或「v预期内容」）。
            # 统一入口带 `_input_box_is_empty` 复验（旧版文字路径不验证清空结果、图片残留清不掉
            # 也继续粘贴）；清不干净直接跳过本次，绝不叠发。
            if attempt > 1 or had_residue:
                if not clear_input_box_residue(hwnd, cur_layout, allow_foreground=True):
                    log(f"⚠️ [前台清空残留失败(尝试 {attempt}/{max_attempts})] 输入框仍非空，放弃本次粘贴防叠发...")
                    restore_user_foreground(user_orig_hwnd, hwnd)
                    continue
                # 前台清空后重新点一次输入框确认焦点仍在（clear_input_box_images 会点输入框右侧）
                post_click_client_point(hwnd, input_safe_x, input_safe_y)
                time.sleep(0.02)

            # 照片落框基线与后台同口径：粘贴前重新抓一帧，避免把聚焦光标/清框变化算进去
            fg_stage_base = img_pre
            if image_path:
                _fg_base_img, _, _ = grab_wechat_window(hwnd)
                if _fg_base_img is not None and _fg_base_img.size == img_pre.size:
                    fg_stage_base = _fg_base_img

            # Ctrl+V 粘贴（前台通道）
            try:
                user32.keybd_event(0x11, 0, 0, 0)
                user32.keybd_event(0x56, 0, 0, 0)
                time.sleep(0.02)
                user32.keybd_event(0x56, 0, 0x0002, 0)
                user32.keybd_event(0x11, 0, 0x0002, 0)
                time.sleep(0.10)
            except Exception:
                restore_user_foreground(user_orig_hwnd, hwnd)
                continue

            if not image_path:
                img_stage, _, _ = grab_wechat_window(hwnd)
                staged_ok = bool(img_stage and input_box_has_text(img_stage, cur_layout))
                if not staged_ok:
                    log(f"⚠️ [前台粘贴未生效(尝试 {attempt}/{max_attempts})] 输入框未出现待发文字，放弃本次回车防误判...")
                    restore_user_foreground(user_orig_hwnd, hwnd)
                    continue
                # 前台真实按键理论上不会丢 Ctrl，但残留旧 v/异常时同样拦下，清框后重试
                txt_res = _input_box_text_residue(img_stage, cur_layout, final_reply)
                if txt_res:
                    log(f"⚠️ [前台粘贴疑似只键入字面量「{txt_res}」(尝试 {attempt}/{max_attempts})] 清空后重试，绝不误发...")
                    clear_input_box_residue(hwnd, cur_layout, allow_foreground=True)
                    restore_user_foreground(user_orig_hwnd, hwnd)
                    continue
                # 2026-12-20 22:15 按用户要求：文字路径取消前台 OCR 内容核对（input_box_content_ok），
                # 墨迹入框即回车；实际发出内容以读库核对为准。
            else:
                # 照片粘贴后确认输入框出现图片预览，没出现就不按 Enter，防误发。
                # 判据与后台共用 wait_photo_staged（轮询 + 帧差 + OCR 残留）。
                staged, img_stage, delta, _residue, reason = wait_photo_staged(hwnd, cur_layout, fg_stage_base)
                if not staged:
                    log(f"⚠️ [前台照片粘贴异常(尝试 {attempt}/{max_attempts})] 输入框{reason}（变化 {delta}px）→ 清空后重试...")
                    clear_input_box_residue(hwnd, cur_layout, allow_foreground=True)
                    restore_user_foreground(user_orig_hwnd, hwnd)
                    continue
                pre_send_box_px = _input_box_content_px(img_stage, cur_layout)

            # 回车发送 + 还原焦点
            try:
                user32.keybd_event(0x0D, 0, 0, 0)
                time.sleep(0.02)
                user32.keybd_event(0x0D, 0, 0x0002, 0)
                time.sleep(0.04)
            finally:
                restore_user_foreground(user_orig_hwnd, hwnd)

        # 5. 发送验收（2026-12-20 22:15 按用户要求重构；22:36 压缩等待提速）：
        #    文字：不再做绿底气泡差分（OCR/像素比对都不做），只看输入框墨迹是否被 Enter
        #    清空（像素墨迹判定）——清空即认为已发出，实际内容以读库核对（_db_expect_outgoing）为准；
        #    照片：无读库文本可核对，保留聊天区像素变化验收防重复发图。
        time.sleep(0.08)
        # 读库优先验收：文字与照片都以「微信数据库真实入库」为准；离屏/遮挡时像素验收仅作兜底。
        if verify_snap is not None:
            db_v = _db_sync_verify(target, "image" if image_path else "text", final_reply, verify_snap, timeout=2.8)
            if db_v.get("status") == "ok":
                send_success = True
                send_unverified = False
                success_mode = "foreground" if use_foreground else "background"
                if verify_out is not None:
                    verify_out["verified"] = True
                log(f"✅ [读库验收通过] 已在微信数据库确认{'照片' if image_path else '文字'}真实入库【{target}】(耗时 {db_v.get('elapsed', 0):.3f}s, local_id={db_v.get('entry', {}).get('local_id')})")
                restore_user_foreground(user_orig_hwnd, hwnd)
                break
            if db_v.get("status") == "misdirected":
                log(f"🚫 [安全熔断-读库发现串发] 消息出现在其他会话表而非【{target}】，立即终止重试以防重复串发！")
                restore_user_foreground(user_orig_hwnd, hwnd)
                restore_clipboard(clip_snap, retries=2, delay=0.03)
                return False
            # 读库超时绝不能再用「输入框已清空」当成功——Ctrl+V 丢 Ctrl 键入的 'V' 被 Enter 发出后，
            # 输入框同样会变空（实测 local_id=144 把字面量 V 发给了好友却报后台成功）。
            # 直接交给下一轮前台 keybd_event 兜底；下一轮开头的 early_db 检查会兜住迟到的入库防重发。
            unexpected = db_v.get("unexpected_target_text")
            extra = f"，目标会话出现非预期内容「{str(unexpected)[:30]}」" if unexpected else ""
            log(f"⚠️ [读库验收未确认(尝试 {attempt}/{max_attempts})] {db_v.get('elapsed', 0):.1f}s 内未查到预期入库内容{extra}，跳过像素判定并切换下一通道重试...")
            restore_user_foreground(user_orig_hwnd, hwnd)
            continue
        img_post, _, _ = grab_wechat_window(hwnd)
        restore_user_foreground(user_orig_hwnd, hwnd)

        if image_path:
            # 照片验收（2026-12-22 加固）：
            # ① Enter 后输入框预览应被清空——清空=消息已提交，哪怕新图片气泡还没渲染
            #    出来也绝不重发（防重复发图），只继续等气泡；等不到按未验证处理（保留截图）。
            # ② 预览仍在框里=Enter 没生效，允许清空后重试（不会重复）。
            # ③ 图片上传/缩略图渲染比文字慢：轮询最多 2.5s 等新图片气泡出现，不再一锤定音。
            deadline = time.monotonic() + 2.5
            verdict_img = None
            box_still_has = False
            box_cleared = False
            post_px = None
            while True:
                if img_post is not None:
                    px = _input_box_content_px(img_post, cur_layout)
                    post_px = px
                    empty_now = _input_box_is_empty(img_post, cur_layout)
                    if empty_now is True:
                        box_cleared = True
                        box_still_has = False
                    elif empty_now is False:
                        # 框里仍有东西（预览/文字）：和发送前的内容量比，判断是不是预览没发出去
                        if pre_send_box_px is not None:
                            still_thr = max(PHOTO_BOX_EMPTY_PX + 30, int(pre_send_box_px * 0.5))
                            if px is not None and px >= still_thr:
                                box_still_has = True
                                box_cleared = False
                            elif px is not None and px < max(PHOTO_BOX_EMPTY_PX, int(pre_send_box_px * 0.35)):
                                box_cleared = True
                                box_still_has = False
                            else:
                                box_still_has = True
                                box_cleared = False
                        elif px is not None and px >= PHOTO_STAGED_MIN_DELTA:
                            box_still_has = True
                            box_cleared = False
                        else:
                            # 只有少量非空（可能是残字），不盲目重发，按已提交未验证处理
                            box_cleared = True
                            box_still_has = False
                    v = verify_chat_area_changed(img_pre, img_post, cur_layout)
                    # 预览还在框里时，聊天区变化可能只是对方新消息/动画，不能当发送成功
                    if v is True and not box_still_has:
                        verdict_img = True
                        break
                    if v == "UNCERTAIN":
                        verdict_img = "UNCERTAIN"
                    elif verdict_img is None:
                        verdict_img = False
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.18)
                img_post, _, _ = grab_wechat_window(hwnd)
            if verdict_img is True:
                send_success = True
                success_mode = "foreground" if use_foreground else "background"
                if verify_out is not None:
                    verify_out["verified"] = True
                break
            if box_still_has:
                # Enter 确实没把预览发出去：清空后重试（有清晰证据，重发不会重复）
                log(f"⚠️ [照片验收未通过(尝试 {attempt}/{max_attempts})] 输入框仍残留图片预览（Enter 未生效，{post_px}px），清空后重试...")
                if not clear_input_box_residue(hwnd, cur_layout, allow_foreground=True):
                    log(f"⚠️ [照片清空残留失败(尝试 {attempt}/{max_attempts})] 输入框仍非空，本次跳过防叠图...")
                restore_user_foreground(user_orig_hwnd, hwnd)
                time.sleep(0.12)
                continue
            # 输入框已空（Enter 已提交）或无法判定：按已提交/未验证处理，绝不盲目重发
            log(f"⚠️ [照片验收无法判定] 聊天区变化不足以确认新图片气泡（输入框{'已清空' if box_cleared else '状态未知'}，残留 {post_px}px），安全熔断按已发出处理防重复发图，请留意好友【{target}】是否收到。")
            send_success = True
            send_unverified = True
            success_mode = "foreground" if use_foreground else "background"
            if verify_out is not None:
                verify_out["verified"] = False
            break
        # 文字验收：只看输入框墨迹是否被 Enter 清空（像素判定，非 OCR 文本比对）。
        # 清空 = 文字已随 Enter 发出；实际发出内容随后由读库核对（_db_expect_outgoing）确认。
        # 2026-12-22 加固：单次 0.1s 补等覆盖不了 Qt 偶发慢处理 → 轮询最多 0.7s 直到墨迹清空；
        # 全程抓不到画面时按「未验证但已按发出处理」防重复发送，不误判成 Enter 未生效。
        deadline_txt = time.monotonic() + 0.7
        saw_txt_frame = False
        txt_cleared = False
        img_chk = img_post
        while True:
            if img_chk is not None:
                saw_txt_frame = True
                if not input_box_has_text(img_chk, cur_layout):
                    txt_cleared = True
                    break
            if time.monotonic() >= deadline_txt:
                break
            time.sleep(0.10)
            img_chk, _, _ = grab_wechat_window(hwnd)
        if txt_cleared:
            send_success = True
            success_mode = "foreground" if use_foreground else "background"
            break
        if not saw_txt_frame:
            log(f"⚠️ [发送未验证] Enter 后无法抓图确认输入框状态，按已发出处理防重复发送，结果以读库核对为准。")
            send_success = True
            send_unverified = True
            success_mode = "foreground" if use_foreground else "background"
            break
        log(f"⚠️ [Enter 未生效(尝试 {attempt}/{max_attempts})] 输入框仍残留文字（等待 0.7s 仍未清空），清空后重新发送...")
        clear_input_box_residue(hwnd, cur_layout, allow_foreground=False)
        time.sleep(0.05)

    if not send_success:
        # 所有尝试都失败时务必清掉输入框里可能残留的预览/文字：否则下一条消息按 Enter
        # 会把旧内容一起带出去（照片场景误发旧图，文字场景旧前缀粘进下一条）。
        leftover = clear_input_box_residue(hwnd, cur_layout, allow_foreground=True)
        what = "图片预览/残留" if image_path else "文字残留"
        log(f"🧹 [发送失败] 收尾清空输入框{what}：{'已清空' if leftover else '未能确认清空'}")

    # 最后再确保一次前台焦点回到用户原窗口
    restore_user_foreground(user_orig_hwnd, hwnd)

    # 按快照还原用户原剪贴板（文本/图片/文件列表），避免发送后把用户复制的内容冲掉
    restore_clipboard(clip_snap, retries=4, delay=0.03)

    if send_success and send_unverified:
        if image_path:
            log(f"⚠️ [照片发送未验证] 已尝试发送给【{target}】，但未能抓图确认，请留意是否收到。")
        else:
            log(f"⚠️ [发送未验证] 已按发出处理并登记防重复，但未能抓图验证好友【{target}】是否收到，请留意确认！")
    elif send_success:
        if success_mode == "foreground":
            if image_path:
                log(f"✅ [前台兜底发图成功] 已把照片发送给【{target}】！(后台通道未成功，已切前台提权并还原焦点)")
            else:
                log(f"✅ [前台兜底秒回成功] 已回复【{target}】！(后台通道未成功，已切前台提权并还原焦点)")
        else:
            if image_path:
                log(f"✅ [后台静默发图成功] 已把照片发送给【{target}】！(遮挡/后台直达，物理鼠标 0 移动，前台焦点已复原)")
            else:
                log(f"✅ [后台静默秒回成功] 已回复【{target}】！(遮挡/后台直达，物理鼠标 0 移动，前台焦点已复原)")
    else:
        if image_path:
            log(f"❌ [照片发送失败] {max_attempts} 次尝试后均未能确认发出（预览未落框或 Enter 未生效），请检查微信窗口状态或图片文件。")
        else:
            log(f"❌ [发送脱靶告警] {max_attempts} 次尝试后均未检测到绿底气泡增量！")
        # 发不出去就停 noway：避免账号继续匹配/聊天，而回复全丢在微信侧
        pause_noway("微信发送失败")

    return send_success

def _virtual_screen_rect():
    """返回虚拟桌面物理坐标 (vx, vy, vw, vh)；异常时回退主屏。"""
    try:
        vx = int(user32.GetSystemMetrics(76))
        vy = int(user32.GetSystemMetrics(77))
        vw = int(user32.GetSystemMetrics(78))
        vh = int(user32.GetSystemMetrics(79))
    except Exception:
        vx = vy = 0
        vw = vh = 0
    if vw <= 0 or vh <= 0:
        vx = vy = 0
        try:
            vw = int(user32.GetSystemMetrics(0)) or 1920
            vh = int(user32.GetSystemMetrics(1)) or 1080
        except Exception:
            vw, vh = 1920, 1080
    return vx, vy, vw, vh


def _rect_visible_ratio(rect):
    """窗口矩形落在虚拟桌面内的可见面积比例（0~1）。"""
    vx, vy, vw, vh = _virtual_screen_rect()
    w = max(1, int(rect.right - rect.left))
    h = max(1, int(rect.bottom - rect.top))
    ix1, iy1 = max(int(rect.left), vx), max(int(rect.top), vy)
    ix2, iy2 = min(int(rect.right), vx + vw), min(int(rect.bottom), vy + vh)
    return max(0, ix2 - ix1) * max(0, iy2 - iy1) / float(w * h)


def _pick_visible_wechat_rect(hwnd):
    """选出微信回到桌面时的可见坐标：优先用 GUI 保存的 saved_window_rect，不可见则居中主屏。"""
    vx, vy, vw, vh = _virtual_screen_rect()
    x = y = None
    w = h = 0
    try:
        cfg = load_config()
        sr = cfg.get("saved_window_rect") if isinstance(cfg, dict) else None
        if isinstance(sr, (list, tuple)) and len(sr) >= 4:
            x, y, w, h = (int(sr[0]), int(sr[1]), int(sr[2]), int(sr[3]))
    except Exception:
        x = y = None
        w = h = 0
    if w < 300 or h < 200:
        try:
            r = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(r)):
                w = max(300, int(r.right - r.left))
                h = max(200, int(r.bottom - r.top))
        except Exception:
            pass
    if w < 300 or h < 200:
        w, h = 1100, 750
    # 窗口比桌面还大时收缩到桌面内
    w = min(w, max(300, vw))
    h = min(h, max(200, vh))
    if x is not None and y is not None:
        probe = wintypes.RECT(left=x, top=y, right=x + w, bottom=y + h)
        if _rect_visible_ratio(probe) >= 0.5:
            return int(x), int(y), int(w), int(h)
    # saved_window_rect 缺失/离屏：居中放到主屏
    x = vx + max(0, (vw - w) // 2)
    y = vy + max(0, (vh - h) // 2)
    return int(x), int(y), int(w), int(h)


def restore_wechat_to_desktop(hwnd, reason="", force=False):
    """把离屏/隐藏/最小化的微信窗口主动召回到桌面可见位置（静默、不置顶、不抢焦点）。

    返回 True 表示确实执行了召回；窗口本来就在桌面上可见时返回 False。
    force=True 时无论当前是否可见都按 saved_window_rect 重新摆回桌面（发送失败兜底用）。
    """
    try:
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        r = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return False
        iconic = bool(user32.IsIconic(hwnd))
        visible = bool(user32.IsWindowVisible(hwnd))
        if not force and not iconic and visible and _rect_visible_ratio(r) >= 0.35:
            return False
        x, y, w, h = _pick_visible_wechat_rect(hwnd)
        if iconic:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if not visible:
            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        ok = bool(user32.SetWindowPos(
            hwnd, 0, x, y, w, h,
            0x0004 | 0x0010 | 0x0040,  # SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW
        ))
        time.sleep(0.18)  # 等 Qt 重新渲染一帧，后续 PrintWindow 才是新鲜画面
        why = f"（{reason}）" if reason else ""
        if ok:
            log(f"🪟 [主动召回桌面] 微信处于离屏/不可见/最小化状态{why}，已把微信移回桌面可见位置 ({x}, {y}, {w}x{h})，不抢焦点")
        else:
            log(f"⚠️ [主动召回桌面] SetWindowPos 失败{why}，微信仍在离屏/不可见位置")
        return ok
    except Exception as e:
        log(f"⚠️ [主动召回桌面] 移动微信窗口异常: {e}")
        return False


def send_reply_instant(hwnd, rect, layout, target, final_reply, image_path=None, verify_out=None):
    """离屏窗口兜底包装：窗口完全/大部移出虚拟屏幕时 PrintWindow 像素不刷新（抓到的永远是旧帧），
    导致输入框残留/落框/清空三个像素门全部失真。这里在「大部分不可见」时用 SWP_NOACTIVATE
    临时把窗口挪回虚拟屏幕内执行原发送流程；发送成功 finally 恢复原离屏坐标（不激活、不抢前台），
    发送失败则不再塞回离屏，直接召回桌面可见位置便于人工处理。
    """
    orig_l = orig_t = 0
    moved = False
    try:
        if hwnd and user32.IsWindow(hwnd) and not user32.IsIconic(hwnd):
            r = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(r)):
                vx = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
                vy = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
                vw = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
                vh = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
                if vw <= 0 or vh <= 0:
                    vx, vy = 0, 0
                    vw, vh = int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
                w, h = max(1, r.right - r.left), max(1, r.bottom - r.top)
                ix1, iy1 = max(r.left, vx), max(r.top, vy)
                ix2, iy2 = min(r.right, vx + vw), min(r.bottom, vy + vh)
                vis_area = max(0, ix2 - ix1) * max(0, iy2 - iy1)
                if vis_area < int(0.35 * w * h):
                    new_x = max(vx, min(int(r.left), vx + vw - w)) if w < vw else vx
                    new_y = max(vy, min(int(r.top), vy + vh - h)) if h < vh else vy
                    orig_l, orig_t = int(r.left), int(r.top)
                    # SWP_NOSIZE(0x1) | SWP_NOZORDER(0x4) | SWP_NOACTIVATE(0x10)
                    if user32.SetWindowPos(hwnd, 0, new_x, new_y, 0, 0, 0x0001 | 0x0004 | 0x0010):
                        moved = True
                        log(f"🪟 [离屏临时移回] 微信窗口可见面积不足 35%（当前 x={orig_l}, y={orig_t}），临时移回屏幕 ({new_x}, {new_y}) 发送，完成后恢复原位置")
                        # 强制触发 Qt 重绘并给足首帧渲染时间（原 0.20s 实测经常还没重绘完就抓了旧帧去核验顶栏）
                        try:
                            user32.InvalidateRect(hwnd, None, True)
                            user32.UpdateWindow(hwnd)
                        except Exception:
                            pass
                        time.sleep(0.45)
    except Exception:
        moved = False
    result = False
    try:
        result = _send_reply_instant_impl(
            hwnd, rect, layout, target, final_reply,
            image_path=image_path, verify_out=verify_out,
        )
        return result
    finally:
        if moved:
            try:
                if result:
                    user32.SetWindowPos(hwnd, 0, orig_l, orig_t, 0, 0, 0x0001 | 0x0004 | 0x0010)
                else:
                    # 输入/发送失败：别再把微信塞回离屏，按保存的桌面位置召回，便于人工查看处理
                    if not restore_wechat_to_desktop(hwnd, "发送失败", force=True):
                        user32.SetWindowPos(hwnd, 0, orig_l, orig_t, 0, 0, 0x0001 | 0x0004 | 0x0010)
            except Exception:
                pass


# ── 每分钟一次「输入框可用性」探针（只粘贴、绝不发送）────────────────────────
# 目的：验证「消息能否放进微信输入框」这条链路是否还通。连续 3 次失败 = 回复必然发不出去，
# 此时暂停 noway，避免账号继续聊天而回复全丢在微信侧。
_INPUT_PROBE = {"at": 0.0, "fails": 0, "auto_paused": False}
INPUT_PROBE_TEXT = "输入框连通性测试（请忽略）"
# 失败后 5s 内重试；连续第 3 次失败 → 暂停 noway + 推送通知
INPUT_PROBE_RETRY_SEC = 5
# 只在账号空闲时探测：距最近一次微信收发活动超过这个秒数才动手，
# 防止在聊天进行中把测试文字粘进输入框、影响真实回复。
INPUT_PROBE_IDLE_SEC = 60
# 最近一次微信收发活动的时刻（发送/转发时刷新）
_LAST_WECHAT_ACT = [0.0]


def _touch_wechat_activity():
    _LAST_WECHAT_ACT[0] = time.time()
# 推送通知（chuckfang）：无人值守时消息发不出去要能提醒到人
NOTIFY_URL = "https://api.chuckfang.com/jucattt/"


def notify_chuckfang(msg):
    """推一条通知到 chuckfang（失败只记日志，绝不影响主流程）。"""
    try:
        resp = requests.post(NOTIFY_URL, json={"msg": msg}, timeout=5.0)
        log(f"📮 [通知] chuckfang HTTP {resp.status_code}: {resp.text[:100]}")
    except Exception as e:
        log(f"⚠️ [通知] chuckfang 发送失败: {e}")


def _noway_running():
    """读 noway 运行开关（GET /api/ops/pause-state）。读不到返回 None（不猜）。"""
    for bearer in NOWAY_OPS_BEARERS:
        try:
            r = requests.get(
                NOWAY_ROOT_URL + "/api/ops/pause-state",
                headers={"Authorization": "Bearer " + bearer},
                timeout=3.0,
            )
            if r.status_code == 200:
                try:
                    return bool(r.json().get("running"))
                except Exception:
                    return None
            if r.status_code != 401:
                return None
        except Exception:
            return None
    return None


def _noway_resume():
    """自动恢复 noway 运行（只在「探针自己暂停过」之后调用）。"""
    for bearer in NOWAY_OPS_BEARERS:
        try:
            r = requests.post(
                NOWAY_ROOT_URL + "/api/ops/resume",
                json={},
                headers={"Authorization": "Bearer " + bearer},
                timeout=3.0,
            )
            if r.status_code == 200:
                log(f"▶️ [输入框探针] 输入已恢复，自动恢复 noway 运行: {r.text[:140]}")
                return True
            if r.status_code != 401:
                log(f"⚠️ [输入框探针] 自动恢复失败 HTTP {r.status_code}: {r.text[:120]}")
                return False
        except Exception as e:
            log(f"⚠️ [输入框探针] 自动恢复请求异常: {e}")
            return False
    return False


def _input_probe_failed(reason):
    _INPUT_PROBE["fails"] += 1
    n = _INPUT_PROBE["fails"]
    log(f"⚠️ [输入框探针] 第 {n}/3 次失败：{reason}（{INPUT_PROBE_RETRY_SEC}s 后重试）")
    if n < 3:
        return
    if _INPUT_PROBE["auto_paused"]:
        # 已经因为探针暂停过：不再重复暂停、也不再重复通知（用户口径：只发一次）
        log("⏸ [输入框探针] 仍不可用（已处于自动暂停，不重复通知）")
        _INPUT_PROBE["fails"] = 0
        return
    if _noway_running() is False:
        # 现在已经是暂停态，但不是探针造成的（人工暂停）：不接管、不通知、也不会自动恢复
        log("⏸ [输入框探针] noway 已是暂停状态（非探针触发）→ 不接管、不通知")
        _INPUT_PROBE["fails"] = 0
        return
    ok, detail = pause_noway("输入框探针连续 3 次失败")
    if ok and detail != "throttled":
        _INPUT_PROBE["auto_paused"] = True
        notify_chuckfang(f"noway 已暂停：微信输入框连续 3 次不可用（{datetime.now():%H:%M:%S}）")
    _INPUT_PROBE["fails"] = 0


def _probe_input_once(hwnd, layout):
    """在微信当前画面上执行一次「残留检查 → 粘贴 → 墨迹检测 → 清空」。

    返回 (ok, reason)：ok=None 表示抓不到图（本轮跳过，不算失败）。
    """
    img, _, _ = grab_wechat_window(hwnd)
    if not img:
        return None, None
    W, H = img.size
    if _input_box_has_residue(img, layout):
        if not clear_input_box_residue(hwnd, layout, allow_foreground=False):
            return False, "输入框有残留且清不干净"
    # 与发送链路同一坐标口径（输入框安全中心）
    x = int(layout["chat_start_x"] + 0.40 * (W - layout["chat_start_x"]))
    y = int(H - layout["input_h"] * 0.55)
    snap = snapshot_clipboard()
    try:
        if not safe_clipboard_copy(INPUT_PROBE_TEXT):
            return False, "剪贴板写入失败"
        post_click_client_point(hwnd, x, y)
        time.sleep(0.05)
        if not _post_ctrl_key_message(hwnd, 0x56, hold=0.02, settle=0.10):
            return False, "Ctrl+V 投递失败"
        time.sleep(0.15)
        img2, _, _ = grab_wechat_window(hwnd)
        ok = bool(img2 and input_box_has_text(img2, layout))
        # 无论成败都清空探针文字：绝不能留到真实发送里被一起发出去
        cleared = clear_input_box_residue(hwnd, layout, allow_foreground=False)
        if ok and cleared:
            return True, ""
        if ok and not cleared:
            return False, "探针文字已入框但清空失败"
        return False, "粘贴后输入框无墨迹"
    finally:
        restore_clipboard(snap)


def probe_wechat_input(hwnd, rect, layout):
    """每分钟探一次「能否把文字放进微信输入框」：只粘贴、绝不按回车。

    成功静默；失败后 5s 重试，连续 3 次失败暂停 noway 并通知。
    输入失败（尤其是微信仍处于离屏/不可见导致抓图是旧帧）时，主动把微信召回桌面再重试一次，
    避免离屏旧帧被误判成输入不可用而暂停 noway。
    """
    now = time.time()
    # 正常 60s 一次；失败后 5s 一次（第三次失败会暂停并归零）
    interval = 60 if _INPUT_PROBE["fails"] == 0 else INPUT_PROBE_RETRY_SEC
    if now - _INPUT_PROBE["at"] < interval:
        return
    _INPUT_PROBE["at"] = now

    ok, reason = _probe_input_once(hwnd, layout)
    if ok is False:
        # 输入失败：若微信处于离屏/隐藏/最小化，主动召回桌面并重试一次
        if restore_wechat_to_desktop(hwnd, f"输入框探针失败：{reason}"):
            img_after, _, _ = grab_wechat_window(hwnd)
            if img_after:
                try:
                    W2, H2 = img_after.size
                    layout_after = compute_wechat_layout(W2, H2, np.array(img_after))
                    ok, reason = _probe_input_once(hwnd, layout_after)
                except Exception as retry_err:
                    log(f"⚠️ [输入框探针] 召回桌面后重试异常: {retry_err}")
    if ok is None:
        return
    if ok:
        if _INPUT_PROBE["auto_paused"]:
            # 只恢复「探针自己暂停的」：人工暂停不会走到这里（auto_paused 只在暂停成功后置位）
            _noway_resume()
            _INPUT_PROBE["auto_paused"] = False
        log("🧪 [输入框探针] 通过（文字可入框，已清空）")
        _INPUT_PROBE["fails"] = 0
    else:
        _input_probe_failed(reason)

# =============================================================================
# 7. 左右双轨协同感知引擎 (DUAL-TRACK COLLABORATIVE ENGINE)
# =============================================================================
# ── 扫描耗时打点（2026-12-20 22:25，定位消息消费延迟）：
#    单趟 ≥250ms 逐趟记录分相耗时；不满 250ms 的趟次每 30s 汇总一次心跳（趟数/平均/最慢）。
_SCAN_TICK = {"t0": time.monotonic(), "n": 0, "sum": 0.0, "max": 0.0}

def scan_and_reply_wechat(hwnd):
    _t0 = time.perf_counter()
    _phases = []
    def _mark(name):
        _phases.append((name, (time.perf_counter() - _t0) * 1000.0))
    try:
        return _scan_and_reply_impl(hwnd, _mark)
    finally:
        try:
            total_ms = (time.perf_counter() - _t0) * 1000.0
            st = _SCAN_TICK
            st["n"] += 1
            st["sum"] += total_ms
            if total_ms > st["max"]:
                st["max"] = total_ms
            if total_ms >= 250.0:
                parts = " | ".join(f"{n} {v:.0f}ms" for n, v in _phases)
                log(f"⏱ [扫描打点] 本趟 {total_ms:.0f}ms（{parts}）")
            elif time.monotonic() - st["t0"] >= 30.0:
                avg = st["sum"] / max(1, st["n"])
                log(f"⏱ [扫描打点] 近30s心跳：{st['n']} 趟，平均 {avg:.0f}ms，最慢 {st['max']:.0f}ms")
                st.update({"t0": time.monotonic(), "n": 0, "sum": 0.0, "max": 0.0})
        except Exception:
            pass

def _scan_and_reply_impl(hwnd, _mark):
    global LAST_CHAT_HASH, LAST_SIDEBAR_HASH, LAST_HEADER_HASH, LAST_FULL_SCAN_TIME
    global LAST_LAYOUT_KEY, LAST_HEADER_OCR, LAST_SIDEBAR_OCR, LAST_CHAT_OCR
    global LAST_PARSED_CHAT_KEY, LAST_PARSED_CHAT_BUBBLES
    global _WECHAT_ICONIC_PAUSED, SCAN_SKIP_OCR_UNTIL
    ensure_default_desktop()
    # 微信被最小化时客户区不渲染 (GetWindowRect 只剩 157x25 占位)，此时无图可抓，直接跳过本轮，
    # 严禁擅自后台强行 SW_RESTORE 打断用户操作。
    try:
        if user32.IsIconic(hwnd):
            if not _WECHAT_ICONIC_PAUSED:
                _WECHAT_ICONIC_PAUSED = True
                log("⏸️ [暂停监听] 检测到微信已被最小化，转发守护进程暂缓抓图（还原微信或点「隐藏微信至离屏」即可恢复）。")
            return
        if _WECHAT_ICONIC_PAUSED:
            _WECHAT_ICONIC_PAUSED = False
            log("▶️ [恢复监听] 微信窗口已还原/离屏，自动转发已恢复运行。")
    except Exception:
        pass
    cfg = load_config()

    # Noway 回发由独立后台 worker 执行：主扫描绝不在此同步发送（不再被剪贴板 34s 重试卡死）。
    # 后台正在真实操作微信时本轮直接让路（不抓图、不点侧栏、不跑输入框探针），避免干扰发送核验与防串发。
    if _NOWAY_SEND_ACTIVE[0]:
        _mark("noway回发避让")
        return
    _mark("noway预检")

    img_wechat, rect, scale = grab_wechat_window(hwnd)
    if not img_wechat:
        return
    _mark("抓图")

    W, H = img_wechat.size
    if W <= 100 or H <= 100:
        return

    arr_wechat = np.array(img_wechat)
    layout = compute_wechat_layout(W, H, arr_wechat)
    _mark("布局")
    # 每分钟一次输入框可用性探针（只粘贴不发送；连续 3 次失败暂停 noway）。
    # 只在账号空闲时跑：有排队回发、或最近 60s 内有微信收发活动就跳过，
    # 避免聊天进行中往输入框粘测试文字、影响真实回复。
    if (not _NOWAY_SEND_ACTIVE[0]) and NOWAY_REPLY_QUEUE.empty() and (time.time() - _LAST_WECHAT_ACT[0]) >= INPUT_PROBE_IDLE_SEC:
        if WECHAT_SEND_LOCK.acquire(blocking=False):
            try:
                probe_wechat_input(hwnd, rect, layout)
            except Exception as _probe_err:
                log(f"⚠️ [输入框探针] 异常: {_probe_err}")
            finally:
                WECHAT_SEND_LOCK.release()
    # noway 回发已由后台 worker 完成，这里不再同步 drain
    _mark("noway回发")
    # 读库接收的新消息：逐条转发 noway；若命令结果立即返回则当场回发微信
    if process_db_incoming(cfg, hwnd, rect, layout):
        reset_scan_caches(chat_only=False)
        return
    _mark("读库转发")
    # 刚发完回发后的短暂冷却：跳过高开销整窗 OCR（避免把自己发出的绿气泡再 OCR 一遍
    # 阻塞新到的推送）；队列/读库处理已在上方优先完成。
    if time.time() < SCAN_SKIP_OCR_UNTIL:
        return
    # ⚡ 极速常驻路径：读库接收已接管白名单唯一好友时，界面 OCR 只是兜底；
    # 当前顶栏仍是该好友（像素缓存命中，耗时 ~0.2ms）就直接返回，跳过整窗
    # chat/sidebar OCR（实测各 ~1.2s）。此前一次 OCR 扫描会阻塞新到的 noway 推送 1~3 秒。
    try:
        if cfg.get("whitelist_mode", True):
            wl_fast = [w for w in (cfg.get("whitelist") or []) if isinstance(w, str) and w.strip()]
            if len(wl_fast) == 1:
                res_hdr_fast = get_header_ocr_cached(img_wechat, layout)
                title_fast = extract_active_chat_title(res_hdr_fast, layout)
                _mark("顶栏OCR")
                if title_fast:
                    matched_fast, target_fast = _header_title_matches(title_fast, wl_fast)
                    if matched_fast and not is_group_chat_name(title_fast) and _db_receiver_covers(target_fast):
                        LAST_LAYOUT_KEY = (
                            W, H,
                            layout["sidebar_w"], layout["chat_start_x"],
                            layout["header_h"], layout["input_h"],
                        )
                        LAST_HEADER_OCR = res_hdr_fast
                        LAST_FULL_SCAN_TIME = time.time()
                        return
    except Exception:
        pass
    rois = get_wechat_roi_boxes(layout)
    
    # -------------------------------------------------------------------------
    # ⚡ 三轨像素级动态感知哨兵 (Pixel Sentinel + 分轨 ROI 哈希缓存，零无效 OCR 空转)
    # -------------------------------------------------------------------------
    crop_x1 = max(0, int(layout["chat_start_x"] + 10))
    crop_y1 = max(0, int(layout["header_h"] + 10))
    crop_x2 = min(W, int(W - 5))
    crop_y2 = min(H, int(H - int(layout["input_h"] * 0.70)))
    
    chat_patch = arr_wechat[crop_y1:crop_y2, crop_x1:crop_x2]
    curr_chat_hash = hashlib.md5(chat_patch.tobytes()).hexdigest()
    
    hdr_x1, hdr_y1, hdr_x2, hdr_y2 = rois["header"]
    header_patch = arr_wechat[hdr_y1:hdr_y2, hdr_x1:hdr_x2]
    curr_header_hash = hashlib.md5(header_patch.tobytes()).hexdigest()
    
    sidebar_patch = arr_wechat[:, :layout["chat_start_x"]]
    sr, sg, sb = sidebar_patch[:, :, 0].astype(int), sidebar_patch[:, :, 1].astype(int), sidebar_patch[:, :, 2].astype(int)
    red_mask = (sr >= 190) & (sg <= 115) & (sb <= 115) & (sr > sg + 55)
    has_red_pixels = np.sum(red_mask) >= 15
    
    curr_sidebar_hash = hashlib.md5(sidebar_patch.tobytes()).hexdigest()
    now_ts = time.time()
    _mark("像素哨兵")

    layout_key = (
        W, H,
        layout["sidebar_w"], layout["chat_start_x"],
        layout["header_h"], layout["input_h"],
    )
    layout_changed = (layout_key != LAST_LAYOUT_KEY)

    whitelist_mode = cfg.get("whitelist_mode", True)
    whitelist = [w for w in (cfg.get("whitelist") or []) if isinstance(w, str)]
    blacklist = [b for b in (cfg.get("blacklist") or []) if isinstance(b, str)]
    ignored_keywords = cfg.get("ignored_keywords", [])

    def is_valid_non_whitelist_target(name_str):
        if not name_str or len(str(name_str).strip()) < 2:
            return False
        n = str(name_str).strip()
        if any(b_name in n for b_name in blacklist if b_name.strip()):
            return False
        if is_group_chat_name(n):
            return False
        if n in ["微信", "搜索", "文件传输助手", "朋友圈", "订阅号", "服务通知", "腾讯新闻"]:
            return False
        return True

    # 顶栏轨道优先：标题是目标判定的前提，据此可跳过无关轨道的 OCR
    header_changed = layout_changed or (curr_header_hash != LAST_HEADER_HASH) or (LAST_HEADER_OCR is None)
    if header_changed:
        LAST_HEADER_OCR = get_header_ocr_cached(img_wechat, layout)
        LAST_HEADER_HASH = curr_header_hash
    res_header = LAST_HEADER_OCR or []
    active_right_title = extract_active_chat_title(res_header, layout)

    # 群聊/黑名单右栏硬熔断：右栏一旦判定为群聊或黑名单，严禁回落左栏绿条（防止被无人数标识的左栏击穿）
    right_hard_blocked = False
    if active_right_title:
        if is_group_chat_name(active_right_title):
            right_hard_blocked = True
        elif not whitelist_mode and not is_valid_non_whitelist_target(active_right_title):
            right_hard_blocked = True
        elif blacklist and is_name_matched_strict(active_right_title, blacklist)[0]:
            right_hard_blocked = True

    header_match_target = ""
    if not right_hard_blocked and whitelist_mode and active_right_title:
        matched_right, right_target = _header_title_matches(active_right_title, whitelist)
        if matched_right:
            header_match_target = right_target

    # 单好友模式：当前会话已是唯一白名单好友时无需 OCR 左侧会话列表（已无其他目标需红点切入）；
    # 顶栏已确认不是白名单好友时无需 OCR 聊天区（只保留侧栏红点切入逻辑）。
    single_target_active = bool(whitelist_mode and len(whitelist) == 1 and header_match_target)
    skip_sidebar_ocr = single_target_active
    skip_chat_ocr = right_hard_blocked or (whitelist_mode and bool(active_right_title) and not header_match_target)

    sidebar_changed = (not skip_sidebar_ocr) and (
        layout_changed or (curr_sidebar_hash != LAST_SIDEBAR_HASH) or (LAST_SIDEBAR_OCR is None)
    )
    chat_changed = (not skip_chat_ocr) and (
        layout_changed or (curr_chat_hash != LAST_CHAT_HASH) or (LAST_CHAT_OCR is None)
    )

    # 若三轨画面均无像素变动、无红点、无待重试任务且距离上次扫描 < 1.0 秒：直接 20ms 极速放行！
    if (not header_changed) and (not sidebar_changed) and (not chat_changed) and not has_red_pixels and (now_ts - LAST_FULL_SCAN_TIME) < 1.0:
        return

    LAST_LAYOUT_KEY = layout_key
    LAST_FULL_SCAN_TIME = now_ts

    # 按需分轨局部 ROI 精准裁剪 OCR（未变动区域 0ms 直接复用缓存，非白名单静态红点不再空转整窗 OCR）
    if skip_sidebar_ocr:
        LAST_SIDEBAR_HASH = None
        LAST_SIDEBAR_OCR = None
    elif sidebar_changed:
        LAST_SIDEBAR_OCR = ocr_sidebar(img_wechat, layout)
        LAST_SIDEBAR_HASH = curr_sidebar_hash

    if skip_chat_ocr:
        LAST_CHAT_HASH = None
        LAST_CHAT_OCR = None
    elif chat_changed:
        LAST_CHAT_OCR = ocr_crop_roi(img_wechat, rois["chat"], max_w=1280)
        LAST_CHAT_HASH = curr_chat_hash
    _mark("分轨OCR")

    res_header = LAST_HEADER_OCR or []
    res_sidebar = LAST_SIDEBAR_OCR or []
    res_chat = LAST_CHAT_OCR or []
    if not (res_header or res_sidebar or res_chat):
        return
        
    sidebar_w = layout["sidebar_w"]
    chat_start_x = layout["chat_start_x"]
    
    # -------------------------------------------------------------------------
    # 轨 1: 左侧会话全局看板 (提取高浓度绿色激活项 & 红点列表)
    # -------------------------------------------------------------------------
    session_items = []
    for b, txt, sc in res_sidebar:
        cx = (b[0][0] + b[1][0]) / 2.0
        cy = (b[0][1] + b[2][1]) / 2.0
        if sidebar_w <= cx <= chat_start_x and (layout["header_h"] + 5) <= cy <= (layout["total_h_px"] - 20):
            session_items.append((cy, cx, txt.strip(), b))
            
    session_items.sort(key=lambda x: x[0])
    
    active_green_text = None
    max_green_count = 0
    red_badge_candidates = []
    
    for cy, cx, text_clean, b in session_items:
        if any(b_name in text_clean for b_name in blacklist if b_name.strip()):
            continue
            
        # 统计该行绿色像素强度 (寻找真正被激活的会话，转 int 杜绝浅色背景回绕溢出)
        min_y = max(0, int(cy - 18))
        max_y = min(H, int(cy + 18))
        patch = arr_wechat[min_y:max_y, sidebar_w:chat_start_x]
        pr, pg, pb = patch[:, :, 0].astype(int), patch[:, :, 1].astype(int), patch[:, :, 2].astype(int)
        green_pixels = np.sum((pg > pr + 25) & (pg > pb + 25) & (pg > 80))
        
        if green_pixels > 1200 and green_pixels > max_green_count:
            max_green_count = green_pixels
            active_green_text = text_clean
            
        # 判定是否有新消息红点 (基于文字动态几何锚定)
        if whitelist_mode:
            matched, target = is_name_matched_strict(text_clean, whitelist)
        else:
            matched = is_valid_non_whitelist_target(text_clean)
            # 提取纯净的好友昵称（剥离行首红点计数与尾部消息预览）
            clean_name = re.sub(r'^\d{1,2}(?=[^\d])', '', text_clean).strip()
            target = re.split(r'\s+', clean_name, maxsplit=1)[0].strip()
        if matched and has_red_badge_by_text_anchor(arr_wechat, b, layout, scale=scale):
            red_badge_candidates.append((cy, target))
                
    # -------------------------------------------------------------------------
    # 🌟 会话目标识别与门禁 (Whitelist Gating / Non-Whitelist Firewall)
    # -------------------------------------------------------------------------
    current_active_target = None

    if not right_hard_blocked:
        if whitelist_mode:
            # 白名单模式：右栏顶栏严格匹配（含唯一长昵称 1 字 OCR 容错），仅右栏无标题时才回落左栏绿条
            if header_match_target:
                current_active_target = header_match_target
            elif not active_right_title and active_green_text:
                matched_left, left_target = is_name_matched_strict(active_green_text, whitelist, is_header=False)
                if matched_left:
                    current_active_target = left_target
        else:
            # 非白名单模式：允许回复普通单人好友，强制过滤黑名单、服务号与群聊
            if active_right_title and is_valid_non_whitelist_target(active_right_title):
                current_active_target = active_right_title.strip()
            elif active_green_text and is_valid_non_whitelist_target(active_green_text):
                clean_green = re.sub(r'^\d{1,2}(?=[^\d])', '', active_green_text).strip()
                current_active_target = re.split(r'\s+', clean_green, maxsplit=1)[0].strip()
    
    if current_active_target:
        enable_image_vision = bool(cfg.get("enable_image_vision", True))
        enable_voice_to_text = bool(cfg.get("enable_voice_to_text", False))

        # 聊天区画面未变（哈希/布局/屏蔽词均一致）时直接复用气泡解析结果：
        # parse_chat_bubbles_chromatic 内部会对「有气泡无文字」区域反复补 OCR 且无缓存，
        # 静置时每轮都调用会持续触发 ONNX 推理（此前空载高 CPU 的主因之一）。
        try:
            ignored_key = tuple(str(k) for k in ignored_keywords) if isinstance(ignored_keywords, list) else ()
        except Exception:
            ignored_key = ()
        parse_key = (curr_chat_hash, layout_key, ignored_key)
        if LAST_PARSED_CHAT_KEY == parse_key and LAST_PARSED_CHAT_BUBBLES is not None:
            chat_bubbles = LAST_PARSED_CHAT_BUBBLES
        else:
            chat_bubbles = parse_chat_bubbles_chromatic(
                res_chat, img_wechat, layout, ignored_keywords,
                skip_voice_duration=True
            )
            LAST_PARSED_CHAT_KEY = parse_key
            LAST_PARSED_CHAT_BUBBLES = chat_bubbles
        _mark("气泡解析")

        # 🎙️ 步骤 A: 语音自动转文字（仅当开启且存在未转写的左侧语音气泡时安全触发）
        if mv_engine is not None and enable_voice_to_text:
            try:
                now_v = time.time()
                # 清理 5 分钟前的语音去重缓存
                expired_keys = [k for k, ts in VOICE_CONVERTED_CACHE.items() if now_v - ts > 300]
                for ek in expired_keys:
                    VOICE_CONVERTED_CACHE.pop(ek, None)

                pending_voices = mv_engine.detect_pending_voice_bubbles(res_chat, img_wechat, layout, chat_bubbles, scale=scale)
                for vc in pending_voices:
                    v_key = (current_active_target, int(vc["cy"] // 25), vc["duration"])
                    if v_key in VOICE_CONVERTED_CACHE:
                        continue
                    VOICE_CONVERTED_CACHE[v_key] = now_v
                    ok_v = mv_engine.trigger_voice_to_text_safe(hwnd, vc, ocr_engine, grab_wechat_window, log, scale=scale)
                    if ok_v:
                        reset_scan_caches(chat_only=True)
                        return
            except Exception as e:
                log(f"⚠️ [语音识别异常，已跳过] {e}")

        pending_bubbles, combined_text = extract_pending_incoming_messages(chat_bubbles) if chat_bubbles else ([], "")
        pending_images = []
        if mv_engine is not None and enable_image_vision:
            try:
                pending_images = mv_engine.detect_pending_image_bubbles(img_wechat, layout, res_chat, chat_bubbles)
                if pending_images and pending_bubbles:
                    # 屏蔽落入图片/截图内部的零碎 OCR 文字，交给视觉模型整体看图
                    pending_bubbles = mv_engine.filter_text_bubbles_overlapping_images(pending_bubbles, pending_images)
                    combined_text = "，".join(b["text"].strip() for b in pending_bubbles if b["text"].strip())
            except Exception as e:
                log(f"⚠️ [图片检测异常，已降级纯文本] {e}")
                pending_images = []

        # 若微信语音转文字失败提示出现在消息里，转为自然对话提示
        if combined_text and mv_engine is not None and any(h in combined_text for h in mv_engine.VOICE_FAIL_HINTS):
            combined_text = "（好友发来一段语音但系统无法识别语音内容，请用主人自然口语礼貌告诉对方刚那条语音没听清、让打字说一下）"

        has_pending_msg = bool((pending_bubbles and combined_text) or pending_images)
        if not has_pending_msg and chat_bubbles:
            # 当前会话已无待回复消息（最新气泡为我方发出的绿底）：
            # 清掉该好友的已处理/已转发指纹，避免下次发来同样内容（例如再次「？状态」）时
            # 被旧指纹误判成重复消息而静默跳过。
            LAST_PROCESSED_SIGNATURE.pop(current_active_target, None)
            LAST_FORWARDED_SIGNATURE.pop(current_active_target, None)
        # 🔥 第一道铁闸：只要当前好友有未回复新消息（文字或图片），绝对锁定在当前窗口就地秒回！
        if has_pending_msg:
            if _db_receiver_covers(current_active_target):
                # 读库接收已接管该好友的新消息检测与 noway 转发；界面 OCR 只负责
                # 发送/纠偏，不再重复转发同一待回复气泡（避免同一条消息触发两次命令）。
                return
            def _make_sig(p_bubbles, c_text, p_imgs):
                # 指纹只由「待回复内容」组成，不再包含气泡 y 坐标/可见气泡总数：
                # 聊天滚动后，新消息会落在与旧消息相同的底部像素位置，可见气泡数也可能相同，
                # 位置指纹会碰撞（实测 10:02 与 10:09 两条「？状态」指纹完全相同 → 10:09 被跳过）。
                norm_texts = tuple(
                    re.sub(r"\s+", "", str(b.get("text") or "").strip())
                    for b in (p_bubbles or [])
                )
                if p_imgs:
                    img_hashes = tuple(im["img_hash"] for im in p_imgs)
                    return ("IMG", current_active_target, norm_texts, img_hashes)
                return ("TXT", current_active_target, norm_texts, re.sub(r"\s+", "", str(c_text or "").strip()))

            current_sig = _make_sig(pending_bubbles, combined_text, pending_images)
            if LAST_PROCESSED_SIGNATURE.get(current_active_target) != current_sig:

                # 🌟 极速动态像素沉降判定 (Dynamic Pixel Settling):
                # 短暂等待 0.35 秒 (人类打字发句最小停顿)，若右侧气泡像素无变动，立即判定发送完毕并转发！
                # 若检测到右侧像素哈希发生改变（连发新气泡、主人手动回复或用户切窗），重新校验并增量聚合！
                time.sleep(0.35)
                img_latest, _, _ = grab_wechat_window(hwnd)
                if img_latest:
                    latest_arr = np.array(img_latest)
                    if latest_arr.shape[:2] != (H, W):
                        # 沉降期间窗口尺寸变动，本轮安全跳过由下轮按新尺寸重扫
                        reset_scan_caches(chat_only=False)
                        return
                    latest_patch = latest_arr[crop_y1:crop_y2, crop_x1:crop_x2]
                    new_chat_hash = hashlib.md5(latest_patch.tobytes()).hexdigest()
                    if new_chat_hash != curr_chat_hash:
                        time.sleep(0.15) # 等待微信 Qt5 文字渲染排版彻底完成
                        img_settled, _, _ = grab_wechat_window(hwnd)
                        if img_settled:
                            st_W, st_H = img_settled.size
                            layout_lat = compute_wechat_layout(st_W, st_H, img_settled)
                            rois_lat = get_wechat_roi_boxes(layout_lat)
                            # 沉降后复核顶栏标题，防止沉降期间切窗串话
                            res_hdr_lat = ocr_header(img_settled, layout_lat)
                            settled_title = extract_active_chat_title(res_hdr_lat, layout_lat)
                            if settled_title:
                                if is_group_chat_name(settled_title) or not _header_title_matches(settled_title, [current_active_target])[0]:
                                    log(f"🛑 [沉降期切窗熔断] 检测到窗口已切换至【{settled_title}】，取消原【{current_active_target}】回复。")
                                    reset_scan_caches(chat_only=False)
                                    return

                            res_lat = ocr_crop_roi(img_settled, rois_lat["chat"], max_w=None)
                            chat_bubbles_lat = parse_chat_bubbles_chromatic(
                                res_lat, img_settled, layout_lat, ignored_keywords,
                                skip_voice_duration=True
                            )
                            pending_lat, combined_lat = extract_pending_incoming_messages(chat_bubbles_lat) if chat_bubbles_lat else ([], "")
                            imgs_lat = []
                            if mv_engine is not None and enable_image_vision:
                                try:
                                    imgs_lat = mv_engine.detect_pending_image_bubbles(img_settled, layout_lat, res_lat, chat_bubbles_lat)
                                    if imgs_lat and pending_lat:
                                        pending_lat = mv_engine.filter_text_bubbles_overlapping_images(pending_lat, imgs_lat)
                                        combined_lat = "，".join(b["text"].strip() for b in pending_lat if b["text"].strip())
                                except Exception:
                                    imgs_lat = []
                            if not ((pending_lat and combined_lat) or imgs_lat):
                                # 沉降期间对方撤回/消息消失或主人已手动回复，立即终止放弃本次转发
                                log(f"✋ [沉降期跳过] 检测到【{current_active_target}】当前已无待回复消息（可能已手动回复），取消自动发送。")
                                reset_scan_caches(chat_only=True)
                                return
                            if combined_lat and mv_engine is not None and any(h in combined_lat for h in mv_engine.VOICE_FAIL_HINTS):
                                combined_lat = "（好友发来一段语音但系统无法识别语音内容，请用主人自然口语礼貌告诉对方刚那条语音没听清、让打字说一下）"
                            pending_bubbles = pending_lat
                            combined_text = combined_lat
                            pending_images = imgs_lat
                            current_sig = _make_sig(pending_bubbles, combined_text, pending_images)
                            if LAST_PROCESSED_SIGNATURE.get(current_active_target) == current_sig:
                                return
                        
                if pending_images and combined_text:
                    log(f"\n📩 [当前会话锁定·图文聚合] 收到好友【{current_active_target}】消息({len(pending_bubbles)}条文字 + {len(pending_images)}张图片): \"{combined_text}\"")
                elif pending_images:
                    log(f"\n🖼️ [当前会话锁定·图片识别] 收到好友【{current_active_target}】发来的 {len(pending_images)} 张图片/表情包")
                else:
                    log(f"\n📩 [当前会话锁定·连发聚合] 收到当前好友【{current_active_target}】新消息({len(pending_bubbles)}条): \"{combined_text}\"")

                # 🔗 转发到 noway（配置写死，见 NOWAY_* 常量）；执行结果由 noway 回调推送。
                # 按消息签名去重；转发失败不记签名，下一轮自动重试。
                forwarded = False
                if LAST_FORWARDED_SIGNATURE.get(current_active_target) != current_sig:
                    # 逐条转发：多条气泡拼成一句会让 noway 的命令解析失效
                    # （实测「？暂停，？状态」被当成一个不存在的命令名，什么都不执行）。
                    texts = [b["text"].strip() for b in pending_bubbles if b["text"].strip()]
                    if not texts and pending_images:
                        texts = [""]  # 纯图片：发占位文本
                    all_ok = bool(texts)
                    for t in texts:
                        img_n = len(pending_images) if not t else 0
                        if forward_message_to_webhook(cfg, current_active_target, t, img_n):
                            forwarded = True
                            NOWAY_AWAITING["n"] += 1
                            NOWAY_AWAITING["at"] = time.time()
                            NOWAY_LAST_TARGET["name"] = current_active_target
                        else:
                            all_ok = False
                    if forwarded:
                        # 至少一条成功就记签名（避免重试把成功的那几条再发一遍）；
                        # 全失败时不记，下一轮自动重试。
                        _lru_set(LAST_FORWARDED_SIGNATURE, current_active_target, current_sig)
                        if not all_ok:
                            log("⚠️ [Noway] 部分气泡转发失败（已跳过重试防重复）")
                        # 不阻塞等 noway 回执：回执到达 set() 唤醒事件，主循环随即在
                        # 下一轮 scan 开头的 drain_noway_replies 里发送。
                # 转发成功即推进已处理签名，避免每轮重复沉降
                if forwarded:
                    _lru_set(LAST_PROCESSED_SIGNATURE, current_active_target, current_sig)

                # 本次已处理新消息，返回结束本轮调度
                return

    # -------------------------------------------------------------------------
    # 协同通道 B: 只有确认当前会话已彻底回完(最新为我发出的绿底)，才极速切入其他白名单好友红点
    # -------------------------------------------------------------------------
    if red_badge_candidates:
        now_ts = time.time()
        valid_candidates = []
        for cand_y, cand_target in red_badge_candidates:
            if current_active_target and cand_target == current_active_target:
                continue
            if active_right_title and _header_title_matches(active_right_title, [cand_target])[0]:
                continue
            # 防空转冷却：若 3 秒内刚点击过该联系人且未产生新回复，跳过防死循环
            if cand_target in LAST_CLICKED_CANDIDATE_TIME and (now_ts - LAST_CLICKED_CANDIDATE_TIME[cand_target]) < 3.0:
                continue
            valid_candidates.append((cand_y, cand_target))
            
        if valid_candidates:
            cand_y, cand_target = valid_candidates[0]
            _lru_set(LAST_CLICKED_CANDIDATE_TIME, cand_target, now_ts)
            log(f"\n🔔 [当前已回完·极速切入] 发现白名单好友【{cand_target}】未读红点，正在锁定切入...")
            # 纯后台消息点击切换会话，不激活微信、不抢键盘焦点（离屏可用，与发送前纠偏同款点击）
            
            # 点击左侧联系人项目中心位置 (sidebar_w + 0.45*(chat_start_x - sidebar_w), cand_y)
            click_x = int(layout["sidebar_w"] + 0.45 * (layout["chat_start_x"] - layout["sidebar_w"]))
            post_click_client_point(hwnd, click_x, int(cand_y))
            time.sleep(0.35) # 充分等待 Qt5 引擎将右侧所有新消息气泡 100% 渲染绘制完成
            
            # 强制重置三轨像素哨兵与 ROI OCR 缓存，确保切入后下个周期 100% 触发新鲜识别
            reset_scan_caches(chat_only=False)
            
            # 消除函数递归，直接返回交由外层主循环自然调度，彻底杜绝调用栈累积与内存堆叠
            return

# =============================================================================
# 8. DAEMON MAIN LOOP
# =============================================================================
_BOT_MUTEX_HANDLE = None

def _acquire_single_instance_mutex():
    """基于工作目录哈希创建 Windows Named Mutex，防止同目录双开 Bot 进程互抢焦点与双发"""
    global _BOT_MUTEX_HANDLE
    try:
        dir_hash = hashlib.md5(os.path.normcase(os.path.abspath(BASE_DIR)).encode("utf-8")).hexdigest()[:12]
        mutex_name = f"Local\\WeChatAIBotDev_{dir_hash}"
        handle = kernel32.CreateMutexW(None, False, mutex_name)
        if handle and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _BOT_MUTEX_HANDLE = handle
        return True
    except Exception:
        return True

_PID_FILE_WRITTEN = {"pid": None}


def _write_pid_file():
    try:
        with open(PID_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        _PID_FILE_WRITTEN["pid"] = os.getpid()
    except Exception as e:
        log(f"⚠️ [PID] 写入失败（忽略，不影响运行）：{e}")


def _cleanup_pid_file():
    """退出时只清理自己写的 PID 文件，避免误删新实例的 PID。"""
    pid = _PID_FILE_WRITTEN.get("pid")
    if not pid:
        return
    try:
        if os.path.exists(PID_FILE):
            with open(PID_FILE, "r", encoding="utf-8") as f:
                cur = f.read().strip()
            if cur == str(pid):
                os.remove(PID_FILE)
    except Exception:
        pass


def _note_loop_error(e):
    now = time.time()
    BOT_RUNTIME_STATE["loop_errors"] = int(BOT_RUNTIME_STATE.get("loop_errors", 0)) + 1
    streak = int(BOT_RUNTIME_STATE.get("loop_error_streak", 0)) + 1
    BOT_RUNTIME_STATE["loop_error_streak"] = streak
    msg = f"{type(e).__name__}: {e}"
    BOT_RUNTIME_STATE["last_loop_error"] = msg
    if msg != _LOOP_ERROR_LOG["msg"] or now - _LOOP_ERROR_LOG["at"] >= 30.0 or streak == 1:
        _LOOP_ERROR_LOG["msg"] = msg
        _LOOP_ERROR_LOG["at"] = now
        detail = ""
        try:
            tb = traceback.format_exc(limit=3).strip().splitlines()
            if tb:
                detail = " | " + tb[-1].strip()
        except Exception:
            pass
        log(f"⚠️ [主循环未捕获异常]（连续第 {streak} 次）{msg}{detail}")


def _note_loop_recovered():
    streak = int(BOT_RUNTIME_STATE.get("loop_error_streak", 0) or 0)
    if streak > 0:
        log(f"✅ [主循环] 已从异常中恢复（此前连续 {streak} 次）")
        BOT_RUNTIME_STATE["loop_error_streak"] = 0
        _LOOP_ERROR_LOG["msg"] = ""


def main_loop():
    global _WECHAT_ICONIC_PAUSED
    if not _acquire_single_instance_mutex():
        log("⚠️ [单实例保护] 检测到当前目录已有一个微信转发守护进程在运行，本次重复启动已自动退出。")
        return
    # noway 执行结果的回调监听（推送式，不轮询；端口被占记录状态并由主循环自动重试）
    start_noway_reply_listener()
    _write_pid_file()

    try:
        log("=" * 60)
        log("🚀 微信消息纯转发守护进程【左右双轨协同感知版】已启动")
        log("   左轨看板: 绿色激活项背景判定 + 宽容度红点巡检")
        log("   右轨微观: 顶栏标题交叉锚定 + 贴底气泡真彩流向分析")
        log("   协同仲裁: 三元协同指纹去重，绝不漏掉任何短消息与标点")
        log("=" * 60)
        # 读库接收放在主循环之前同步初始化：这样首次基线建立前 OCR 尚未开始扫描，
        # 不会出现「OCR 和读库同时转发同一条新消息」的竞态；连接失败则自动走 OCR 兜底。
        startup_cfg = load_config()
        db_status = init_db_receiver(startup_cfg)
        # 启动自检 + 就绪通知：后台线程发送（noway 暂不可达时退避重试），不阻塞主循环
        _run_startup_self_check(startup_cfg, db_status)

        while True:
            try:
                ensure_noway_reply_listener()
                hwnd, ver = get_wechat_hwnd()
                _update_wechat_state(hwnd, ver)
                if hwnd:
                    scan_and_reply_wechat(hwnd)
                else:
                    # 微信窗口被关闭/重开：重置暂停标记，避免下次恢复时状态错乱
                    if _WECHAT_ICONIC_PAUSED:
                        _WECHAT_ICONIC_PAUSED = False
                cfg = load_config()
                interval = cfg_float(cfg, "check_interval_seconds", 0.8)
                # 微信真实发送已由后台 worker 接管；主循环保持正常扫描节奏，事件唤醒只用于及时读库接收。
                # worker 发送期间 _NOWAY_SEND_ACTIVE 会让 scan_and_reply_wechat 立即让路，不会互相抢输入框。
                NOWAY_REPLY_WAKE.wait(interval)
                NOWAY_REPLY_WAKE.clear()
                _note_loop_recovered()
            except Exception as e:
                _note_loop_error(e)
                streak = int(BOT_RUNTIME_STATE.get("loop_error_streak", 1) or 1)
                time.sleep(min(5.0, 1.0 + 0.5 * streak))
    finally:
        _cleanup_pid_file()
        try:
            srv = _NOWAY_REPLY_SERVER.get("srv")
            if srv is not None:
                srv.server_close()
        except Exception:
            pass

if __name__ == "__main__":
    main_loop()
