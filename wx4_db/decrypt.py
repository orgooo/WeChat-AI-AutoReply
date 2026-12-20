# -*- coding: utf-8 -*-
"""把微信 4.x 的加密数据库快照解密成普通 SQLite 文件。

来源说明：本文件改编自 Moect（https://github.com/mofan6/Moect，GPL-3.0）
的 wx4/decrypt.py。本项目以 AGPL-3.0 发布，二者按 AGPL-3.0 第 13 条兼容组合，
保留原作者署名并继续以 AGPL-3.0 整体分发。

要点：
  * 微信正在运行时会独占 `.db`，所以先复制快照（含 `-wal`）再解密。
  * 主库之后追加解密 `-wal` 里的增量页（SQLCipher 只加密 WAL 的数据页，
    帧头 24 字节是明文的），这样才拿得到最近未 checkpoint 的消息。
  * 复制快照前后比对文件大小/mtime，若微信正好在写页则自动重试。
"""
from __future__ import annotations

import os
import shutil
import struct
import time

from Cryptodome.Cipher import AES

from .common import (IV_SZ, PAGE_SZ, RESERVE_SZ, SALT_SZ, SQLITE_HDR,
                     verify_enc_key)

WAL_MAGIC = {0x377f0682, 0x377f0683}
WAL_HDR_SZ = 32
WAL_FRAME_HDR_SZ = 24


class DecryptError(RuntimeError):
    pass


class SnapshotError(OSError):
    pass


# ---------------------------------------------------------------------------
# 单页 / 单库
# ---------------------------------------------------------------------------
def decrypt_page(enc_key: bytes, page: bytes, pgno: int) -> bytes:
    """解密一页。第 1 页去掉 16 字节 salt，其余页从 0 开始。"""
    if len(page) < PAGE_SZ:
        page = page + b"\x00" * (PAGE_SZ - len(page))
    iv = page[PAGE_SZ - RESERVE_SZ:PAGE_SZ - RESERVE_SZ + IV_SZ]
    if pgno == 1:
        body = page[SALT_SZ:PAGE_SZ - RESERVE_SZ]
        dec = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(body)
        return SQLITE_HDR + dec + b"\x00" * RESERVE_SZ
    body = page[:PAGE_SZ - RESERVE_SZ]
    dec = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(body)
    return dec + b"\x00" * RESERVE_SZ


def decrypt_file(src: str, dst: str, enc_key: bytes, apply_wal: bool = True,
                 cancel=None) -> dict:
    """解密单个库；返回统计信息。src 应为快照文件（src + '-wal' 可存在）。"""
    size = os.path.getsize(src)
    total = (size + PAGE_SZ - 1) // PAGE_SZ
    with open(src, "rb") as f:
        page1 = f.read(PAGE_SZ)
    if len(page1) < PAGE_SZ:
        raise DecryptError("文件过小：%s" % src)
    if not verify_enc_key(enc_key, page1):
        raise DecryptError("密钥校验失败（HMAC 不匹配）：%s" % src)

    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        for pgno in range(1, total + 1):
            if cancel and pgno % 256 == 1:
                cancel()
            page = fi.read(PAGE_SZ)
            if not page:
                break
            fo.write(decrypt_page(enc_key, page, pgno))

    info = {"src": src, "dst": dst, "pages": total, "wal_frames": 0}
    if apply_wal:
        wal = src + "-wal"
        if os.path.exists(wal) and os.path.getsize(wal) > WAL_HDR_SZ:
            info["wal_frames"] = merge_wal(dst, wal, enc_key, cancel=cancel)
    return info


def merge_wal(db_path: str, wal_path: str, enc_key: bytes, cancel=None) -> int:
    """把加密 WAL 里的增量页解密后写回已解密的库。

    WAL 布局：32 字节文件头（明文）+ N × [24 字节帧头(明文) + 4096 字节加密页]。
    只应用「帧里的 salt 与文件头当前 salt 相同」的帧，避免 checkpoint 后的
    旧世代帧把新页覆盖掉。
    """
    with open(wal_path, "rb") as wal:
        header = wal.read(WAL_HDR_SZ)
        if len(header) < WAL_HDR_SZ:
            return 0
        magic, _version, page_size = struct.unpack_from(">III", header, 0)
        if magic not in WAL_MAGIC:
            raise DecryptError("WAL 文件头无效，请重试")
        if page_size not in (0, PAGE_SZ):
            raise DecryptError("WAL 页大小不受支持")
        salts = struct.unpack_from(">II", header, 16)
        size = os.fstat(wal.fileno()).st_size
        last_commit = committed_pages = 0
        while wal.tell() + WAL_FRAME_HDR_SZ + PAGE_SZ <= size:
            if cancel:
                cancel()
            frame = wal.read(WAL_FRAME_HDR_SZ)
            pgno, commit = struct.unpack_from(">II", frame, 0)
            wal.seek(PAGE_SZ, os.SEEK_CUR)
            if not pgno:
                break
            if struct.unpack_from(">II", frame, 8) == salts and commit:
                last_commit, committed_pages = wal.tell(), commit
        if not last_commit:
            return 0

        wal.seek(WAL_HDR_SZ)
        applied = 0
        with open(db_path, "r+b") as database:
            while wal.tell() < last_commit:
                if cancel:
                    cancel()
                frame = wal.read(WAL_FRAME_HDR_SZ)
                page = wal.read(PAGE_SZ)
                if len(frame) != WAL_FRAME_HDR_SZ or len(page) != PAGE_SZ:
                    raise DecryptError("WAL 快照不完整，请重试")
                pgno = struct.unpack_from(">I", frame, 0)[0]
                if struct.unpack_from(">II", frame, 8) != salts or pgno > committed_pages:
                    continue
                database.seek((pgno - 1) * PAGE_SZ)
                database.write(decrypt_page(enc_key, page, pgno))
                applied += 1
            database.truncate(committed_pages * PAGE_SZ)
        return applied


# ---------------------------------------------------------------------------
# 一致性快照
# ---------------------------------------------------------------------------
def file_sig(path: str):
    """返回文件的 (size, mtime_ns)；不存在/不可读时返回 None。"""
    try:
        st = os.stat(path)
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def snapshot_db(src: str, tmpdir: str, retries: int = 4) -> str:
    """复制一份与 WAL 处于同一世代的一致性快照，返回快照主库路径。

    复制前后比对 (size, mtime_ns)，若微信刚好在写库/checkpoint 则重试；
    这样 WAL 合并到主库时不会把旧世代帧或撕裂页写进去。
    """
    os.makedirs(tmpdir, exist_ok=True)
    dst = os.path.join(tmpdir, os.path.basename(src))
    wal_src = src + "-wal"
    wal_dst = dst + "-wal"
    last_err = None
    for attempt in range(retries):
        for p in (wal_dst, dst + "-shm", dst):
            try:
                os.remove(p)
            except OSError:
                pass
        try:
            main_before = file_sig(src)
            if main_before is None:
                raise SnapshotError("源数据库不存在：%s" % src)
            wal_before = file_sig(wal_src)
            shutil.copyfile(src, dst)
            if wal_before is not None:
                shutil.copyfile(wal_src, wal_dst)
            main_after = file_sig(src)
            wal_after = file_sig(wal_src)
            if main_before == main_after and wal_before == wal_after:
                return dst
            last_err = SnapshotError("快照期间源数据库发生变化")
        except FileNotFoundError as e:
            # WAL 可能在两次 stat 之间被 checkpoint/reset；重试
            last_err = e
        except PermissionError as e:
            last_err = e
        if attempt + 1 < retries:
            time.sleep(0.02 * (attempt + 1))
    raise SnapshotError("无法取得一致快照：%s" % (last_err or "源文件持续变化"))
