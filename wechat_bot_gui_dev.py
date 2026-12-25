"""WeChat Forwarding Control Center (Pure PySide6 Modern Card UI)."""

import ctypes
import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from ctypes import wintypes

import psutil
import requests
from PySide6.QtCore import QEvent, QModelIndex, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication, QIcon, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QWidget,
)

from ui.pages import (
    HomePage,
    NowayPage,
    SandboxPage,
    WhitelistPage,
)
from ui.theme import build_ui_font, theme_manager
from ui.widgets import ConfirmDialog, FramelessMainWindow, ToastManager

# Force UTF-8 stdout when available (pythonw may have stdout=None)
if hasattr(sys.stdout, "reconfigure") and sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

if getattr(sys, "frozen", False):
    WORKSPACE_DIR = os.path.dirname(sys.executable)
    RESOURCE_DIR = getattr(sys, "_MEIPASS", WORKSPACE_DIR)
else:
    WORKSPACE_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = WORKSPACE_DIR

CONFIG_FILE = os.path.join(WORKSPACE_DIR, "wechat_config_dev.json")
LOG_FILE = os.path.join(WORKSPACE_DIR, "wechat_bot_dev.log")
PID_FILE = os.path.join(WORKSPACE_DIR, "wechat_bot_dev.pid")
BOT_SCRIPT = os.path.join(WORKSPACE_DIR, "wechat_ai_bot_dev.py")


# ---------------------------------------------------------------------------
# noway 后端服务（本地转发后端，默认端口 6656）
# ---------------------------------------------------------------------------
def _resolve_noway_dir() -> str:
    """定位 noway 工程目录：显式 NOWAY_DIR > 兄弟目录 ..\\noway > D:////code////noway。"""
    env_dir = (os.environ.get("NOWAY_DIR") or "").strip()
    candidates: list[str] = []
    if env_dir:
        candidates.append(env_dir)
    candidates.append(os.path.normpath(os.path.join(WORKSPACE_DIR, "..", "noway")))
    candidates.append(r"C:\code\noway")
    candidates.append(r"D://code//noway")
    for cand in candidates:
        if os.path.isdir(os.path.join(cand, "target", "debug")) or os.path.isdir(
            os.path.join(cand, "target", "release")
        ):
            return os.path.abspath(cand)
    for cand in candidates:
        if os.path.isdir(cand):
            return os.path.abspath(cand)
    return os.path.abspath(candidates[1])


NOWAY_DIR = _resolve_noway_dir()
NOWAY_PORT = 6656
NOWAY_START_TIMEOUT = 25.0
NOWAY_EXE_CANDIDATES = (
    os.path.join(NOWAY_DIR, "target", "debug", "wxwebhook.exe"),
    os.path.join(NOWAY_DIR, "target", "release", "wxwebhook.exe"),
)
NOWAY_STDOUT = os.path.join(NOWAY_DIR, "logs", "local_stdout.txt")
NOWAY_STDERR = os.path.join(NOWAY_DIR, "logs", "local_stderr.txt")
# 与 D:////code////start_all.ps1 保持同一套本地启动环境（改动需两边同步）
NOWAY_ENV = {
    "DATABASE_URL": "sqlite://data/noway.db",
    "SERVER_PORT": str(NOWAY_PORT),
    "AUTH_TOKEN": "test-auth-token",
    "CHAT_TOKEN": "test-chat-token",
    "LOCAL_TEST": "true",
    "LOCAL_NO_SIDE_EFFECTS": "1",
}


def _is_port_listening(port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _strip_ansi_text(text: str) -> str:
    """去掉 tracing 输出的 ANSI 颜色控制序列（日志面板纯文本显示用）。"""
    if not text or chr(27) not in text:
        return text
    out = []
    i = 0
    n = len(text)
    esc = chr(27)
    while i < n:
        if text[i] == esc and i + 1 < n and text[i + 1] == "[":
            j = text.find("m", i + 2)
            if j != -1:
                i = j + 1
                continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _read_file_tail(path: str, max_bytes: int = 1200) -> str:
    """读日志文件末尾若干行（去 ANSI 颜色），用于 noway 启动失败时回显原因。"""
    try:
        if not os.path.exists(path):
            return ""
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read(max_bytes)
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return "\n".join(lines[-6:])
    except Exception:
        return ""


# Use private WinDLL instances so argtypes/restype never mutate global ctypes.windll singletons
user32 = ctypes.WinDLL("user32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, ctypes.c_ssize_t)

user32.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenDesktopW.restype = wintypes.HANDLE
user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
user32.SetThreadDesktop.restype = wintypes.BOOL
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.restype = wintypes.BOOL
user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.c_ssize_t]
user32.EnumWindows.restype = wintypes.BOOL
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.c_void_p]
user32.GetWindowPlacement.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, ctypes.c_ssize_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL

_shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
_shell32.ShellExecuteW.restype = ctypes.c_void_p

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
COINIT_APARTMENTTHREADED = 0x2
MAX_LOG_READ_BYTES = 65536


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE

_ole32 = ctypes.WinDLL("ole32", use_last_error=True)
_ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_ole32.CoInitializeEx.restype = ctypes.c_long
_ole32.CoUninitialize.argtypes = []
_ole32.CoUninitialize.restype = None

_thread_local = threading.local()
_wx_hwnd_lock = threading.Lock()
_cached_wx_hwnd = None
_cached_wx_ver = None


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT),
    ]


def _get_virtual_desktop_rect() -> tuple[int, int, int, int]:
    """获取多屏虚拟桌面外包矩形 (vx, vy, vw, vh)，兼容副屏位于主屏左侧/上方（负坐标）场景。"""
    try:
        vx = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
        vy = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
        vw = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
        vh = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
        if vw > 0 and vh > 0:
            return vx, vy, vw, vh
    except Exception:
        pass
    return 0, 0, 1920, 1080


def _is_rect_offscreen(rect: wintypes.RECT) -> bool:
    """判断窗口是否位于多屏虚拟桌面之外（已隐藏离屏），避免把左/上副屏的正常窗口误判为离屏。"""
    vx, vy, vw, vh = _get_virtual_desktop_rect()
    return (
        rect.right <= (vx - 50)
        or rect.bottom <= (vy - 50)
        or rect.left >= (vx + vw + 50)
        or rect.top >= (vy + vh + 50)
    )


def _compute_offscreen_origin(w: int, h: int) -> tuple[int, int]:
    """计算绝对位于所有显示器虚拟桌面之外的离屏隐藏坐标。"""
    vx, vy, _, _ = _get_virtual_desktop_rect()
    return min(vx, 0) - max(int(w), 2000), min(vy, 0) - max(int(h), 2000)


def get_wechat_normal_rect(hwnd):
    """获取微信在正常桌面状态下的坐标与长宽 (即便当前最小化或离屏也能准确提取)"""
    try:
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            r = wp.rcNormalPosition
            w = r.right - r.left
            h = r.bottom - r.top
            if w >= 400 and h >= 300 and not _is_rect_offscreen(r):
                return [int(r.left), int(r.top), int(w), int(h)]
    except Exception:
        pass
    try:
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w >= 400 and h >= 300 and not _is_rect_offscreen(rect):
            return [int(rect.left), int(rect.top), int(w), int(h)]
    except Exception:
        pass
    return None


def ensure_default_desktop(force: bool = False):
    """Ensure current thread is attached to Default desktop once before EnumWindows."""
    if not force and getattr(_thread_local, "desktop_attached", False):
        return
    try:
        h_desk = user32.OpenDesktopW("Default", 0, False, 0x01FF)
        if h_desk:
            user32.SetThreadDesktop(h_desk)
            user32.CloseDesktop(h_desk)
        _thread_local.desktop_attached = True
    except Exception:
        pass


_WECHAT_PROC_NAMES = {"wechat.exe", "weixin.exe"}


def _get_hwnd_process_name(hwnd) -> str:
    """获取窗口所属进程镜像文件名（小写），失败返回空串。"""
    h_proc = None
    try:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        h_proc = _kernel32.OpenProcess(0x1000, False, pid.value)
        if not h_proc:
            return ""
        buf_len = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if _kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(buf_len)):
            return os.path.basename(buf.value).lower()
    except Exception:
        pass
    finally:
        if h_proc:
            try:
                _kernel32.CloseHandle(h_proc)
            except Exception:
                pass
    return ""


def _get_window_effective_size(hwnd) -> tuple[int, int]:
    """获取窗口的有效尺寸 (最小化时 Windows 只给出 157x25 的占位矩形，需回退到正常放置尺寸)。"""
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


def _is_valid_wechat_hwnd(hwnd) -> tuple[bool, int | None]:
    """Fast check whether a cached HWND is still an active non-shell WeChat main window."""
    if not hwnd or not user32.IsWindow(hwnd):
        return False, None
    class_buff = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, class_buff, 256)
    c = class_buff.value
    is_wx_v4 = "Qt51514QWindowIcon" in c
    is_wx_v3 = "WeChatMainWndForPC" in c
    if not is_wx_v4 and not is_wx_v3:
        return False, None
    proc_name = _get_hwnd_process_name(hwnd)
    if proc_name and proc_name not in _WECHAT_PROC_NAMES:
        return False, None
    if not proc_name and not is_wx_v3:
        return False, None
    w_px, h_px = _get_window_effective_size(hwnd)
    if w_px < 300 or h_px < 200:
        return False, None
    wname = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, wname, 256)
    if wname.value == "Weixin" and not user32.IsWindowVisible(hwnd):
        return False, None
    return True, (4 if is_wx_v4 else 3)


def get_wechat_hwnd(force_refresh: bool = False):
    """Locate the active WeChat 3.x/4.x main window handle and version with fast-path caching."""
    global _cached_wx_hwnd, _cached_wx_ver
    if not force_refresh:
        with _wx_hwnd_lock:
            cached_hwnd = _cached_wx_hwnd
        if cached_hwnd:
            ok, ver = _is_valid_wechat_hwnd(cached_hwnd)
            if ok:
                with _wx_hwnd_lock:
                    _cached_wx_ver = ver
                return cached_hwnd, ver
            with _wx_hwnd_lock:
                if _cached_wx_hwnd == cached_hwnd:
                    _cached_wx_hwnd = None
                    _cached_wx_ver = None

    ensure_default_desktop()
    candidates = []

    def enum_proc(hwnd, lp):
        class_buff = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buff, 256)
        c = class_buff.value
        is_wx_v4 = "Qt51514QWindowIcon" in c
        is_wx_v3 = "WeChatMainWndForPC" in c
        if is_wx_v4 or is_wx_v3:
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

            # 微信 4.0 空壳代理窗口：标题固定为 "Weixin" 且不可见或尺寸极小（不误隐藏英文版微信真实主窗）
            is_shell = t == "Weixin" and (not is_vis or w_px < 300 or h_px < 200)
            if is_shell:
                if is_vis:
                    try:
                        user32.ShowWindow(hwnd, 0)  # SW_HIDE 静默隐藏空壳代理窗口
                    except Exception:
                        pass
                return True

            if w_px >= 300 and h_px >= 200:
                is_main_title = t in ("微信", "WeChat", "Weixin")
                ver = 4 if is_wx_v4 else 3
                candidates.append((is_main_title, is_vis, not is_iconic, area, hwnd, ver))
        return True

    cb = WNDENUMPROC(enum_proc)
    user32.EnumWindows(cb, 0)

    if candidates:
        candidates.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
        hwnd, ver = candidates[0][4], candidates[0][5]
        with _wx_hwnd_lock:
            _cached_wx_hwnd, _cached_wx_ver = hwnd, ver
        return hwnd, ver

    with _wx_hwnd_lock:
        _cached_wx_hwnd = None
        _cached_wx_ver = None
    return None, None


def _safe_float(val, default: float, min_v: float | None = None, max_v: float | None = None) -> float:
    try:
        if val is None or isinstance(val, bool):
            out = float(default)
        else:
            out = float(val)
    except Exception:
        out = float(default)
    if min_v is not None:
        out = max(min_v, out)
    if max_v is not None:
        out = min(max_v, out)
    return out


class _BridgeSignals(QObject):
    """Thread-safe Qt signals for background monitor and async sandbox requests."""

    monitorUpdated = Signal(str, str, str, str, str, str, str, bool, int)
    sandboxFinished = Signal(str)
    sendFinished = Signal(str)
    botActionFinished = Signal(str, str, str)
    nowayActionFinished = Signal(str, str, str)


class _NowayAutoStartError(Exception):
    """「随转发自动启动 noway」失败时中止转发启动（Fail-Fast）。"""


class WeChatBotGUI(FramelessMainWindow):
    """Main WinUI 3 style control center window built with pure PySide6."""

    def __init__(self):
        ico_file = self._resolve_icon_path()
        self._app_icon = QIcon(ico_file) if ico_file else QIcon()
        super().__init__(
            title="微信消息转发 · 控制中心",
            app_icon=self._app_icon,
        )
        self.resize(1100, 740)
        self.setMinimumSize(940, 650)

        self._config_load_error: str | None = None
        self.config_data = self.load_config()
        self.log_pos = 0
        self.noway_log_pos = 0
        self._log_source = "bot"  # bot = wechat_bot_dev.log; noway = noway/logs/local_stdout.txt
        self._log_gen = 0
        self._log_lock = threading.Lock()
        self.is_monitoring = True
        self.sandbox_img_path = ""
        self._bot_pid_lock = threading.Lock()
        self._cached_bot_pid = None
        self._bot_action_busy = False
        self._bot_user_stopped = False
        self._bot_down_ticks = 0
        self._bot_auto_retry_after = 0.0
        self._last_noway_running = None
        self._last_auto_resume_ts = 0.0
        self._noway_pid_lock = threading.Lock()
        self._cached_noway_pid = None
        self._noway_op_lock = threading.Lock()
        self._noway_action_busy = False
        self._last_ui_wx = None
        self._last_ui_bot = None
        self._last_ui_noway = None
        self._last_ui_offscreen = None
        self._last_bot_iconic_paused = False
        self._signals = _BridgeSignals(self)
        self._signals.monitorUpdated.connect(self._apply_monitor_state)
        self._signals.sandboxFinished.connect(self._on_sandbox_finished)
        self._signals.sendFinished.connect(self._on_send_finished)
        self._signals.botActionFinished.connect(self._on_bot_action_finished)
        self._signals.nowayActionFinished.connect(self._on_noway_action_finished)

        self._route_map: dict[str, QWidget] = {}
        self._init_pages()
        self._init_navigation()
        self._connect_signals()
        self._selection_guards = [
            (self.whitelistPage.listWl, (self.whitelistPage.btnDelWl,)),
            (self.whitelistPage.listBl, (self.whitelistPage.btnDelBl,)),
        ]
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)
        self.load_settings_to_ui()
        theme_manager.register_window(self)
        self.start_background_monitors()
        if self._config_load_error:
            err_msg = self._config_load_error
            QTimer.singleShot(
                200,
                lambda msg=err_msg: self._alert_error("配置文件语法异常已自动备份", msg),
            )
        # 转发守护进程常驻：控制中心启动后自动确保后台守护进程在运行
        QTimer.singleShot(500, self._auto_ensure_bot_running)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress and isinstance(obj, QWidget):
            try:
                if obj.window() is self:
                    for view, keep_btns in self._selection_guards:
                        if not view.isVisible():
                            continue
                        sel_model = view.selectionModel()
                        has_sel = (
                            (sel_model is not None and sel_model.hasSelection())
                            or view.currentIndex().isValid()
                        )
                        if not has_sel:
                            continue
                        if obj is view or view.isAncestorOf(obj):
                            continue
                        if any(obj is b or b.isAncestorOf(obj) for b in keep_btns):
                            continue
                        view.clearSelection()
                        view.setCurrentIndex(QModelIndex())
            except RuntimeError:
                pass
        return super().eventFilter(obj, event)

    @staticmethod
    def _resolve_icon_path() -> str:
        for fname in (
            "wechat_sky_blue_unread_ai_v4.ico",
            "wechat_sky_blue_v2.ico",
            "wechat_sky_blue_ai_v3.ico",
            "wechat_blue.ico",
        ):
            for base_dir in (WORKSPACE_DIR, RESOURCE_DIR):
                p = os.path.join(base_dir, fname)
                if os.path.exists(p):
                    return p
        return ""

    def _init_pages(self):
        self.homePage = HomePage(self)
        for lbl in (
            self.homePage.lblWxStatus,
            self.homePage.lblBotStatus,
            self.homePage.lblNowayStatus,
        ):
            lbl.setFont(build_ui_font(14, QFont.Weight.DemiBold))
            # 状态标签强制单行显示：避免启动/停止时卡片高度跳动（关闭自动换行与向下拉伸）
            lbl.setWordWrap(False)
            lbl.setMinimumHeight(lbl.fontMetrics().height())
        self.homePage.lblBotStatus.setToolTip(
            "启动前请将微信左侧消息列表滑至顶层，防止消息识别不到"
        )
        self.homePage.lblNowayStatus.setToolTip(
            f"noway 转发后端服务（端口 {NOWAY_PORT}）\n目录：{NOWAY_DIR}\n日志：{NOWAY_STDERR}"
        )
        self.whitelistPage = WhitelistPage(self)
        self.sandboxPage = SandboxPage(self)
        # noway 后台管理网页（内嵌 rule_editor.html，走本地 noway 服务）
        self.nowayPage = NowayPage(NOWAY_DIR, NOWAY_PORT, NOWAY_ENV, self)
        # 聊天审查页：内嵌 rule-canvas-ui 构建页，经 ?tab=chatreview 直达聊天审查页签
        self.chatReviewPage = NowayPage(
            NOWAY_DIR,
            NOWAY_PORT,
            NOWAY_ENV,
            self,
            page_path="/chat-review",
            page_title="聊天审查",
            page_description=(
                "直接嵌入 noway 聊天记录审查页：左侧会话列表、右侧微信式聊天详情，"
                "支持时间/账号/关键词筛选与消息右键处置（拉黑、黑名单、永久拒绝）。"
                f"数据走本地 noway 服务 http://127.0.0.1:{NOWAY_PORT}/api/rule-editor。"
            ),
            default_tab="chatreview",
            url_tokens=True,
        )

    def _register_page(self, route_key: str, widget: QWidget, icon_name: str, text: str):
        self._route_map[route_key] = widget
        self.pageStack.addWidget(widget)
        self.sidebar.addNavItem(route_key, icon_name, text)

    def switch_to_route(self, route_key: str):
        page = self._route_map.get(route_key)
        if page is not None:
            # 进入聊天审查页时刷新一次：聊天记录持续更新，避免停留在旧列表
            if route_key == "chatreview":
                try:
                    page.reload_web()
                except Exception:
                    pass
            self.pageStack.setCurrentWidget(page)
            self.sidebar.setCurrentRoute(route_key)

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def _init_navigation(self):
        self._register_page("home", self.homePage, "home", "控制台")
        self._register_page("whitelist", self.whitelistPage, "people", "白名单")
        self._register_page("sandbox", self.sandboxPage, "bot", "测试沙盒")
        self._register_page("chatreview", self.chatReviewPage, "chat", "聊天审查")
        self._register_page("noway", self.nowayPage, "server", "noway 后台")
        self.sidebar.routeSelected.connect(self.switch_to_route)

        self._themeNavItem = self.sidebar.addNavItem(
            route_key="toggleTheme",
            icon_name="theme",
            text="切换主题",
            bottom=True,
            selectable=False,
            on_click=self.toggle_theme_mode,
        )
        self.switch_to_route("home")

    def _connect_signals(self):
        # Home page（转发守护进程常驻，无「启动转发」按钮）
        self.homePage.btnStop.clicked.connect(self.stop_bot)
        self.homePage.btnRestart.clicked.connect(self.restart_bot)
        self.homePage.btnHideWx.clicked.connect(self.toggle_offscreen_wechat)
        self.homePage.btnShortcut.clicked.connect(self.create_desktop_shortcut)
        self.homePage.btnOpenLog.clicked.connect(self.open_log_file)
        self.homePage.btnClearLog.clicked.connect(self.clear_logs)
        self.homePage.chkNowayLog.toggled.connect(self._on_log_source_toggled)

        # noway service card
        self.homePage.btnStartNoway.clicked.connect(self.start_noway)
        self.homePage.btnStopNoway.clicked.connect(self.stop_noway)
        self.homePage.chkAutoStartNoway.toggled.connect(self._on_auto_start_noway_toggled)

        # Whitelist page
        self.whitelistPage.swWlMode.checkedChanged.connect(
            self._on_whitelist_mode_toggled
        )
        self.whitelistPage.btnAddWl.clicked.connect(self.add_whitelist)
        self.whitelistPage.entAddWl.returnPressed.connect(self.add_whitelist)
        self.whitelistPage.btnDelWl.clicked.connect(self.del_whitelist)
        self.whitelistPage.btnAddBl.clicked.connect(self.add_blacklist)
        self.whitelistPage.entAddBl.returnPressed.connect(self.add_blacklist)
        self.whitelistPage.btnDelBl.clicked.connect(self.del_blacklist)

        # Sandbox page: webhook simulation + real send
        self.sandboxPage.btnRunHook.clicked.connect(self.run_hook_sim)
        self.sandboxPage.entHookText.returnPressed.connect(self.run_hook_sim)
        self.sandboxPage.btnRunSend.clicked.connect(self.run_send_sim)
        self.sandboxPage.entSendMsg.returnPressed.connect(self.run_send_sim)
        self.sandboxPage.btnPickImage.clicked.connect(self.pick_send_image)
        self.sandboxPage.btnRunImage.clicked.connect(self.run_send_image_sim)

    def toggle_theme_mode(self):
        """Toggle between Light and Dark themes."""
        is_dark = theme_manager.toggle()
        mode_name = "深色模式" if is_dark else "浅色模式"
        self._toast_info("主题已切换", f"当前已切换至{mode_name}")

    def _toast_success(self, title: str, content: str):
        ToastManager.show(
            self, level="success", title=title, content=content, duration=3000
        )

    def _toast_info(self, title: str, content: str):
        ToastManager.show(
            self, level="info", title=title, content=content, duration=2800
        )

    def _toast_warning(self, title: str, content: str):
        ToastManager.show(
            self, level="warning", title=title, content=content, duration=3500
        )

    def _alert_error(self, title: str, content: str):
        box = ConfirmDialog(title, content, self)
        try:
            box.cancelButton.hide()
            box.yesButton.setText("确定")
            box.exec()
        finally:
            box.deleteLater()

    def _confirm_action(self, title: str, content: str) -> bool:
        box = ConfirmDialog(title, content, self)
        try:
            box.yesButton.setText("确定")
            box.cancelButton.setText("取消")
            return bool(box.exec())
        finally:
            box.deleteLater()

    @staticmethod
    def _sanitize_window_rect(rect_val) -> tuple[int, int, int, int]:
        default_rect = (100, 100, 1100, 750)
        if not isinstance(rect_val, (list, tuple)) or len(rect_val) < 4:
            x, y, w, h = default_rect
        else:
            try:
                x, y, w, h = (
                    int(rect_val[0]),
                    int(rect_val[1]),
                    int(rect_val[2]),
                    int(rect_val[3]),
                )
            except Exception:
                x, y, w, h = default_rect
        if w < 400 or h < 300:
            w, h = default_rect[2], default_rect[3]

        # Validate in Win32 physical pixels (matching GetWindowRect / SetWindowPos across DPI & multi-monitor)
        vx = vy = 0
        vw = vh = 0
        work_left = work_top = 0
        work_w = work_h = 0
        try:
            vx = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
            vy = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
            vw = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
            vh = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
            work = wintypes.RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):  # SPI_GETWORKAREA
                work_left, work_top = int(work.left), int(work.top)
                work_w = int(work.right - work.left)
                work_h = int(work.bottom - work.top)
        except Exception:
            pass

        if vw <= 0 or vh <= 0 or work_w <= 0 or work_h <= 0:
            screen = QGuiApplication.primaryScreen()
            geo = screen.availableGeometry() if screen else None
            dpr = float(screen.devicePixelRatio() or 1.0) if screen else 1.0
            work_left = int(round(geo.x() * dpr)) if geo else 0
            work_top = int(round(geo.y() * dpr)) if geo else 0
            work_w = int(round(geo.width() * dpr)) if geo else 1920
            work_h = int(round(geo.height() * dpr)) if geo else 1080
            if vw <= 0 or vh <= 0:
                vx, vy, vw, vh = work_left, work_top, work_w, work_h

        visible_on_desktop = (
            (x + w) > (vx + 80)
            and x < (vx + vw - 80)
            and y >= (vy - 40)
            and y < (vy + vh - 80)
        )
        if not visible_on_desktop:
            x = work_left + max(50, int((work_w - w) / 2))
            y = work_top + max(50, int((work_h - h) / 2))
        return x, y, w, h

    def closeEvent(self, event):
        """Stop background forwarding daemon and restore off-screen WeChat window on exit."""
        # 1) 先停掉界面监控，避免退出过程中的回调继续触发
        self.is_monitoring = False

        # 2) 关闭控制中心 = 连带停止后台消息转发守护进程（含清理 pid 文件）
        try:
            self.kill_bot_processes()
        except Exception:
            pass

        # noway 服务独立于控制中心运行（与 start_all.ps1 口径一致），关闭窗口不停止它；
        # 需要停止请在控制台点击「停止 noway」。
        # 3) 把离屏中的微信召回桌面（静默还原，不抢焦点）
        try:
            self._restore_wechat_from_offscreen(
                bring_to_front=False, update_ui=False
            )
        except Exception:
            pass
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.removeEventFilter(self)
        super().closeEvent(event)

    def load_config(self):
        def _to_float(val, dft, lo=None, hi=None):
            try:
                out = float(dft) if (val is None or isinstance(val, bool)) else float(val)
            except Exception:
                out = float(dft)
            if lo is not None:
                out = max(lo, out)
            if hi is not None:
                out = min(hi, out)
            return out

        default = {
            "whitelist_mode": True,
            "whitelist": ["帅帅帅帅帅啊"],
            "blacklist": [
                "微信团队",
                "文件传输助手",
                "腾讯新闻",
                "微信支付",
                "服务通知",
                "订阅号消息",
            ],
            "check_interval_seconds": 0.5,
            "ignored_keywords": [
                "按住鼠标",
                "语音输入文字",
                "按住说话",
                "按Enter发送",
                "发送(S)",
            ],
            "enable_image_vision": True,
            "enable_voice_to_text": False,
            "auto_start_noway": True,
            "webhook": {
                "enabled": True,
                "url": "http://127.0.0.1:6656/api/chat/send",
                "secret": "test-chat-token",
                "timeout_seconds": 3.0,
            },
        }
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        default.update(loaded)
                    # 清理已移除的旧版 AI 相关配置项，避免继续写回配置文件
                    for legacy_k in (
                        "ai_engine", "openai_api", "api_key", "api_url", "api_model",
                        "system_prompt", "prompt_preset", "custom_prompt", "friend_personas",
                        "reply_prefix", "include_prefix", "knowledge_base",
                        "reply_delay_seconds", "auto_focus_wechat",
                    ):
                        default.pop(legacy_k, None)
                    # 健壮性：手改配置可能把名单写成 null/非预期类型，统一纠正防启动崩溃
                    wl = default.get("whitelist")
                    default["whitelist"] = (
                        [w for w in wl if isinstance(w, str)]
                        if isinstance(wl, list)
                        else []
                    )
                    bl = default.get("blacklist")
                    default["blacklist"] = (
                        [b for b in bl if isinstance(b, str)]
                        if isinstance(bl, list)
                        else []
                    )
                    wh = default.get("webhook")
                    if not isinstance(wh, dict):
                        wh = {}
                    default["webhook"] = {
                        "enabled": bool(wh.get("enabled", False)),
                        "url": str(wh.get("url") or "").strip(),
                        "secret": str(wh.get("secret") or ""),
                        "timeout_seconds": _to_float(wh.get("timeout_seconds", 3), 3.0, 0.5, 30.0),
                    }
            except Exception as e:
                print(f"Error loading config: {e}")
                bak_note = ""
                try:
                    bak_name = f"wechat_config_dev.corrupt_{time.strftime('%Y%m%d_%H%M%S')}.bak"
                    bak_path = os.path.join(os.path.dirname(os.path.abspath(CONFIG_FILE)), bak_name)
                    shutil.copy2(CONFIG_FILE, bak_path)
                    bak_note = f"\n\n原文件已自动备份至：\n{bak_path}"
                except Exception:
                    pass
                self._config_load_error = (
                    f"读取配置文件 wechat_config_dev.json 失败（可能是手动编辑导致 JSON 语法错误）：\n{e}"
                    f"{bak_note}\n\n当前已临时加载默认配置，请核对并恢复 webhook 地址与好友白名单后再保存。"
                )
        # noway 自动启动开关：兼容手改成字符串或缺失的情况
        _asn = default.get("auto_start_noway", True)
        if isinstance(_asn, str):
            _asn = _asn.strip().lower() in ("1", "true", "yes", "on")
        default["auto_start_noway"] = bool(_asn)
        return default

    def save_config(self) -> bool:
        """Persist self.config_data atomically to CONFIG_FILE with Windows sharing-retry."""
        tmp_path = None
        try:
            cfg_dir = os.path.dirname(os.path.abspath(CONFIG_FILE))
            fd, tmp_path = tempfile.mkstemp(
                prefix=".wechat_config_", suffix=".tmp", dir=cfg_dir
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.config_data, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            last_err = None
            for attempt in range(5):
                try:
                    os.replace(tmp_path, CONFIG_FILE)
                    tmp_path = None
                    last_err = None
                    break
                except PermissionError as e:
                    last_err = e
                    time.sleep(0.03 * (attempt + 1))
            if last_err is not None:
                raise last_err
            return True
        except Exception as e:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            self._alert_error("保存失败", f"保存配置文件失败: {e}")
            return False

    # ------------------------------------------------------------------
    # Settings <-> UI synchronization
    # ------------------------------------------------------------------
    def load_settings_to_ui(self):
        c = self.config_data

        # Whitelist / Blacklist
        self.whitelistPage.swWlMode.blockSignals(True)
        self.whitelistPage.swWlMode.setChecked(bool(c.get("whitelist_mode", True)))
        self.whitelistPage.swWlMode.blockSignals(False)

        self.whitelistPage.listWl.clear()
        for w in c.get("whitelist", []):
            self.whitelistPage.listWl.addItem(w)

        self.whitelistPage.listBl.clear()
        for b in c.get("blacklist", []):
            self.whitelistPage.listBl.addItem(b)

        # noway auto-start option
        self.homePage.chkAutoStartNoway.blockSignals(True)
        self.homePage.chkAutoStartNoway.setChecked(bool(c.get("auto_start_noway", True)))
        self.homePage.chkAutoStartNoway.blockSignals(False)

    def save_ui_to_config(self, show_msg: bool = True):
        self.config_data["whitelist_mode"] = bool(self.whitelistPage.swWlMode.isChecked())
        self.config_data["whitelist"] = [
            self.whitelistPage.listWl.item(i).text()
            for i in range(self.whitelistPage.listWl.count())
        ]
        self.config_data["blacklist"] = [
            self.whitelistPage.listBl.item(i).text()
            for i in range(self.whitelistPage.listBl.count())
        ]

        if self.save_config():
            if show_msg:
                self._toast_success(
                    "保存成功", "配置已成功写入，后台转发守护进程将自动应用最新设置。"
                )

    # ------------------------------------------------------------------
    # Whitelist handlers
    # ------------------------------------------------------------------
    def _on_whitelist_mode_toggled(self, checked: bool):
        old_val = bool(self.config_data.get("whitelist_mode", True))
        new_val = bool(checked)
        if old_val == new_val:
            return
        self.config_data["whitelist_mode"] = new_val
        if not self.save_config():
            self.config_data["whitelist_mode"] = old_val
            self.whitelistPage.swWlMode.blockSignals(True)
            self.whitelistPage.swWlMode.setChecked(old_val)
            self.whitelistPage.swWlMode.blockSignals(False)

    def _on_auto_start_noway_toggled(self, checked: bool):
        old_val = bool(self.config_data.get("auto_start_noway", True))
        new_val = bool(checked)
        if old_val == new_val:
            return
        self.config_data["auto_start_noway"] = new_val
        if not self.save_config():
            self.config_data["auto_start_noway"] = old_val
            self.homePage.chkAutoStartNoway.blockSignals(True)
            self.homePage.chkAutoStartNoway.setChecked(old_val)
            self.homePage.chkAutoStartNoway.blockSignals(False)

    def add_whitelist(self):
        val = self.whitelistPage.entAddWl.text().strip()
        if not val:
            return
        if val not in self.config_data["whitelist"]:
            self.config_data["whitelist"].append(val)
            if self.save_config():
                self.whitelistPage.listWl.addItem(val)
                self.whitelistPage.entAddWl.clear()
            else:
                self.config_data["whitelist"].remove(val)
        else:
            self.whitelistPage.entAddWl.clear()

    def del_whitelist(self):
        row = self.whitelistPage.listWl.currentRow()
        if row < 0:
            return
        item = self.whitelistPage.listWl.item(row)
        if not item:
            return
        val = item.text()
        old_wl = list(self.config_data["whitelist"])
        if val in self.config_data["whitelist"]:
            self.config_data["whitelist"].remove(val)
            if self.save_config():
                self.whitelistPage.listWl.takeItem(row)
            else:
                self.config_data["whitelist"] = old_wl
        else:
            self.whitelistPage.listWl.takeItem(row)

    def add_blacklist(self):
        val = self.whitelistPage.entAddBl.text().strip()
        if not val:
            return
        if val not in self.config_data["blacklist"]:
            self.config_data["blacklist"].append(val)
            if self.save_config():
                self.whitelistPage.listBl.addItem(val)
                self.whitelistPage.entAddBl.clear()
            else:
                self.config_data["blacklist"].remove(val)
        else:
            self.whitelistPage.entAddBl.clear()

    def del_blacklist(self):
        row = self.whitelistPage.listBl.currentRow()
        if row < 0:
            return
        item = self.whitelistPage.listBl.item(row)
        if not item:
            return
        val = item.text()
        old_bl = list(self.config_data["blacklist"])
        if val in self.config_data["blacklist"]:
            self.config_data["blacklist"].remove(val)
            if self.save_config():
                self.whitelistPage.listBl.takeItem(row)
            else:
                self.config_data["blacklist"] = old_bl
        else:
            self.whitelistPage.listBl.takeItem(row)

    def run_hook_sim(self):
        sender = self.sandboxPage.entHookSender.text().strip()
        text = self.sandboxPage.entHookText.text().strip()
        try:
            image_count = max(0, int(self.sandboxPage.entHookImages.text().strip() or "0"))
        except ValueError:
            image_count = 0

        hook = self.config_data.get("webhook") if isinstance(self.config_data.get("webhook"), dict) else {}
        url = str(hook.get("url") or "").strip()
        if not hook.get("enabled") or not url:
            self.sandboxPage.txtHookOut.setPlainText(
                "⚠️ webhook 未启用或未配置 URL。请在 wechat_config_dev.json 的 webhook 段填写 enabled/url。"
            )
            return

        # noway /api/chat/send 需要 content / msg_type 与 Bearer 鉴权；
        # 普通自定义 webhook 仍保持原 payload 与 HMAC 签名语义。
        is_noway_chat = "/api/chat/send" in url
        payload = {
            "source": "wechat",
            "sender": sender,
            "text": text,
            "image_count": image_count,
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        if is_noway_chat:
            payload["content"] = text or ("[微信图片 x%d]" % image_count if image_count else "[微信消息]")
            payload["msg_type"] = 1
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        secret = str(hook.get("secret") or "")
        if is_noway_chat and secret:
            headers["Authorization"] = "Bearer " + secret
        elif secret:
            headers["X-Webhook-Signature"] = hmac.new(
                secret.encode("utf-8"), body, hashlib.sha256
            ).hexdigest()
        timeout = _safe_float(hook.get("timeout_seconds", 3), 3.0, 0.5, 30.0)

        self.sandboxPage.btnRunHook.setEnabled(False)
        self.sandboxPage.btnRunHook.setText("发送中...")
        self.sandboxPage.txtHookOut.setPlainText(
            f"POST {url}\n"
            f"{json.dumps(payload, ensure_ascii=False, indent=2)}\n"
            + "".join(f"{k}: {v}\n" for k, v in headers.items() if k != "Content-Type")
            + "\n等待响应..."
        )

        def _worker():
            try:
                resp = requests.post(url, data=body, headers=headers, timeout=timeout)
                out = f"HTTP {resp.status_code}\n{resp.text[:1000]}"
            except Exception as e:
                out = f"❌ 请求失败: {e}"
            try:
                self._signals.sandboxFinished.emit(out)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_sandbox_finished(self, result_text: str):
        self.sandboxPage.txtHookOut.setPlainText(
            self.sandboxPage.txtHookOut.toPlainText() + "\n" + result_text
        )
        self.sandboxPage.btnRunHook.setEnabled(True)
        self.sandboxPage.btnRunHook.setText("发送")

    def run_send_sim(self):
        target = self.sandboxPage.entSendTarget.text().strip()
        message = self.sandboxPage.entSendMsg.text().strip()
        if not target:
            self._toast_warning("提示", "请先填写要发送的用户（微信备注名）！")
            return
        if not message:
            self._toast_warning("提示", "消息不能为空！")
            return
        running, _pid = self.is_bot_running()
        if running:
            self._toast_warning(
                "提示", "机器人正在运行，会与它抢微信窗口。请先停止机器人再发送。"
            )
            return

        self.sandboxPage.btnRunSend.setEnabled(False)
        self.sandboxPage.btnRunImage.setEnabled(False)
        self.sandboxPage.btnRunSend.setText("发送中...")
        self.sandboxPage.txtSendOut.setPlainText(
            f"🚀 真实发送：目标【{target}】\n内容: {message}\n"
            "正在操作微信窗口，请勿手动操作微信...\n"
        )

        def _worker():
            lines = []
            try:
                import wechat_ai_bot_dev as bot

                # get_wechat_hwnd 返回 (hwnd, 微信大版本)，也可能只有 hwnd
                found = bot.get_wechat_hwnd()
                hwnd = found[0] if isinstance(found, tuple) else found
                if not hwnd:
                    lines.append("❌ 未检测到微信窗口（请先登录 PC 微信）。")
                else:
                    img, rect, _scale = bot.grab_wechat_window(hwnd)
                    if not img:
                        lines.append("❌ 无法抓取微信画面。")
                    else:
                        W, H = img.size
                        layout = bot.compute_wechat_layout(W, H, img)
                        ok = bot.send_reply_instant(hwnd, rect, layout, target, message)
                        lines.append(
                            "✅ 已发送并通过气泡回读校验。"
                            if ok
                            else "⚠️ 发送未确认成功（详见机器人日志输出）。"
                        )
            except Exception as e:
                lines.append(f"❌ 发送异常: {e}")
            try:
                self._signals.sendFinished.emit("\n".join(lines))
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_send_finished(self, result_text: str):
        self.sandboxPage.txtSendOut.setPlainText(
            self.sandboxPage.txtSendOut.toPlainText() + "\n" + result_text
        )
        self.sandboxPage.btnRunSend.setEnabled(True)
        self.sandboxPage.btnRunSend.setText("发送")
        self.sandboxPage.btnRunImage.setEnabled(True)
        self.sandboxPage.btnRunImage.setText("发送照片")

    def pick_send_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要发送的照片",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp *.gif);;所有文件 (*.*)",
        )
        if path:
            self.sandboxPage.entImagePath.setText(path)

    def run_send_image_sim(self):
        target = self.sandboxPage.entSendTarget.text().strip()
        image_path = self.sandboxPage.entImagePath.text().strip().strip('"')
        if not target:
            self._toast_warning("提示", "请先填写要发送的用户（微信备注名）！")
            return
        if not image_path or not os.path.isfile(image_path):
            self._toast_warning("提示", "请选择一张存在的本地照片！")
            return
        running, _pid = self.is_bot_running()
        if running:
            self._toast_warning(
                "提示", "机器人正在运行，会与它抢微信窗口。请先停止机器人再发送照片。"
            )
            return

        self.sandboxPage.btnRunSend.setEnabled(False)
        self.sandboxPage.btnRunImage.setEnabled(False)
        self.sandboxPage.btnRunImage.setText("发送中...")
        self.sandboxPage.txtSendOut.setPlainText(
            f"🚀 真实发送照片：目标【{target}】\n文件: {image_path}\n"
            "正在操作微信窗口，请勿手动操作微信...\n"
        )

        def _worker():
            lines = []
            try:
                import wechat_ai_bot_dev as bot

                found = bot.get_wechat_hwnd()
                hwnd = found[0] if isinstance(found, tuple) else found
                if not hwnd:
                    lines.append("❌ 未检测到微信窗口（请先登录 PC 微信）。")
                else:
                    img, rect, _scale = bot.grab_wechat_window(hwnd)
                    if not img:
                        lines.append("❌ 无法抓取微信画面。")
                    else:
                        W, H = img.size
                        layout = bot.compute_wechat_layout(W, H, img)
                        ok = bot.send_reply_instant(
                            hwnd, rect, layout, target, "", image_path=image_path
                        )
                        lines.append(
                            "✅ 照片已发送并通过输入框/画面校验。"
                            if ok
                            else "⚠️ 照片发送未确认成功（详见机器人日志输出）。"
                        )
            except Exception as e:
                lines.append(f"❌ 发送照片异常: {e}")
            try:
                self._signals.sendFinished.emit("\n".join(lines))
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Process lifecycle & Win32 off-screen WeChat controls
    # ------------------------------------------------------------------
    @staticmethod
    def _iter_candidate_pids() -> list[int]:
        """Enumerate PIDs via Win32 Toolhelp32 snapshot filtered to Python/bot executables."""
        my_pid = os.getpid()
        pids: list[int] = []
        snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap and snap != INVALID_HANDLE_VALUE:
            try:
                pe = PROCESSENTRY32W()
                pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                if _kernel32.Process32FirstW(snap, ctypes.byref(pe)):
                    while True:
                        pid = int(pe.th32ProcessID)
                        if pid != my_pid:
                            exe_name = pe.szExeFile.lower()
                            if "python" in exe_name or "wechat_ai_bot" in exe_name:
                                pids.append(pid)
                        if not _kernel32.Process32NextW(snap, ctypes.byref(pe)):
                            break
                return pids
            except Exception:
                pass
            finally:
                _kernel32.CloseHandle(snap)

        for p in psutil.process_iter(["pid", "name"]):
            try:
                pid = p.info["pid"]
                if pid == my_pid:
                    continue
                exe_name = (p.info.get("name") or "").lower()
                if "python" in exe_name or "wechat_ai_bot" in exe_name:
                    pids.append(pid)
            except Exception:
                pass
        return pids

    def is_target_bot_process(self, proc) -> bool:
        try:
            name = (proc.name() or "").lower()
            if "python" not in name and "wechat_ai_bot" not in name:
                return False
            cmdline = proc.cmdline() or []
            cmd_str = " ".join(str(c) for c in cmdline).lower()
            try:
                exe_str = (proc.exe() or "").lower()
            except Exception:
                exe_str = ""

            # 1. 严格排除所有形态的 GUI 控制中心 (仅匹配进程名与脚本文件名，避免误伤安装目录名)
            gui_keywords = [
                "gui",
                "控制中心",
                "wechat_bot_gui",
                "微信ai自动回复",
                "微信ai回复(开发版)",
                "微信ai回复（开发版）",
                "微信ai回复-开发版",
            ]
            exe_base = os.path.basename(exe_str) if exe_str else ""
            arg_bases = [
                os.path.basename(str(c).strip().strip('"')).lower()
                for c in cmdline
                if c is not None
            ]
            target_names = [name, exe_base, *arg_bases]
            if any(k in t for t in target_names if t for k in gui_keywords):
                return False

            # 2. 严格排除稳定版与其它无关进程
            if (
                "稳定版" in cmd_str
                or "稳定版" in exe_str
                or "wechat_ai_bot_stable" in cmd_str
            ):
                return False

            ws_norm = os.path.normcase(os.path.abspath(WORKSPACE_DIR))

            # 3. 精准命中当前工作目录的开发版后台守护核心 (源码模式与打包模式，严格目录全等防多目录串杀)
            if "python" in name:
                script_arg = None
                skip_next = False
                for arg in cmdline[1:]:
                    s = str(arg).strip().strip('"')
                    if not s:
                        continue
                    if skip_next:
                        skip_next = False
                        continue
                    if s in ("-m", "-c"):
                        script_arg = None
                        break
                    if s in ("-W", "-X", "-Q"):
                        skip_next = True
                        continue
                    if s.startswith("-"):
                        continue
                    script_arg = s
                    break
                if not script_arg or os.path.basename(script_arg).lower() != "wechat_ai_bot_dev.py":
                    return False
                if os.path.isabs(script_arg):
                    arg_dir = os.path.normcase(os.path.dirname(os.path.abspath(script_arg)))
                    return arg_dir == ws_norm
                try:
                    cwd_norm = os.path.abspath(proc.cwd())
                    resolved = os.path.normcase(
                        os.path.dirname(os.path.abspath(os.path.join(cwd_norm, script_arg)))
                    )
                    return resolved == ws_norm
                except Exception:
                    return False

            if "wechat_ai_bot" in name:
                if exe_str:
                    exe_dir = os.path.normcase(os.path.dirname(os.path.abspath(exe_str)))
                    return exe_dir == ws_norm
                return False
        except Exception:
            pass
        return False

    def is_bot_running(self):
        my_pid = os.getpid()
        with self._bot_pid_lock:
            cached_pid = self._cached_bot_pid
        if cached_pid and cached_pid != my_pid:
            try:
                if psutil.pid_exists(cached_pid):
                    p = psutil.Process(cached_pid)
                    if self.is_target_bot_process(p):
                        return True, cached_pid
            except Exception:
                pass
            with self._bot_pid_lock:
                if self._cached_bot_pid == cached_pid:
                    self._cached_bot_pid = None

        if os.path.exists(PID_FILE):
            try:
                with open(PID_FILE, "r", encoding="utf-8") as f:
                    pid_str = f.read().strip()
                if pid_str:
                    pid = int(pid_str)
                    if pid != my_pid and psutil.pid_exists(pid):
                        p = psutil.Process(pid)
                        if self.is_target_bot_process(p):
                            with self._bot_pid_lock:
                                self._cached_bot_pid = pid
                            return True, pid
            except Exception:
                pass

        for pid in self._iter_candidate_pids():
            try:
                proc = psutil.Process(pid)
                if self.is_target_bot_process(proc):
                    with self._bot_pid_lock:
                        self._cached_bot_pid = pid
                    return True, pid
            except Exception:
                pass
        return False, None

    @staticmethod
    def _stop_proc_gracefully(proc) -> bool:
        try:
            proc.terminate()
        except psutil.NoSuchProcess:
            return True
        except Exception:
            return False
        try:
            proc.wait(timeout=0.8)
            return True
        except psutil.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
                return True
            except psutil.NoSuchProcess:
                return True
            except Exception:
                return False
        except Exception:
            return False

    def kill_bot_processes(self) -> bool:
        my_pid = os.getpid()
        with self._bot_pid_lock:
            self._cached_bot_pid = None
        all_stopped = True
        if os.path.exists(PID_FILE):
            pid_removed_ok = True
            try:
                with open(PID_FILE, "r", encoding="utf-8") as f:
                    pid_str = f.read().strip()
                if pid_str:
                    pid = int(pid_str)
                    if pid != my_pid and psutil.pid_exists(pid):
                        p = psutil.Process(pid)
                        if self.is_target_bot_process(p):
                            if not self._stop_proc_gracefully(p):
                                pid_removed_ok = False
                                all_stopped = False
            except Exception:
                pass
            if pid_removed_ok:
                try:
                    os.remove(PID_FILE)
                except Exception:
                    pass

        for pid in self._iter_candidate_pids():
            try:
                proc = psutil.Process(pid)
                if self.is_target_bot_process(proc):
                    if not self._stop_proc_gracefully(proc):
                        all_stopped = False
            except Exception:
                pass

        return all_stopped

    def _set_bot_buttons_enabled(self, enabled: bool):
        self.homePage.btnStop.setEnabled(enabled)
        self.homePage.btnRestart.setEnabled(enabled)

    def _on_bot_action_finished(self, level: str, title: str, content: str):
        self._bot_action_busy = False
        self._set_bot_buttons_enabled(True)
        if level == "error":
            # 自动拉起失败时退避，避免每轮监控重复弹错
            self._bot_auto_retry_after = time.time() + 30.0
        # 停止守护时微信已从离屏释放回原位，同步切换按钮文案（仅在主线程操作控件）
        if title == "已停止" and "还原回桌面" in (content or ""):
            try:
                self._last_ui_offscreen = False
                self.homePage.btnHideWx.setText("隐藏微信至离屏")
                self.homePage.btnHideWx.setIconName("hide")
            except Exception:
                pass
        if level == "success":
            self._toast_success(title, content)
        elif level == "info":
            self._toast_info(title, content)
        else:
            self._alert_error(title, content)

    # ------------------------------------------------------------------
    # noway 后端服务控制
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_noway_exe() -> str | None:
        for path in NOWAY_EXE_CANDIDATES:
            if os.path.exists(path):
                return path
        return None

    @staticmethod
    def _norm_win_path(path: str) -> str:
        r"""规范化 Windows 路径用于前缀比较：去掉 \\?\ 前缀、统一反斜杠与大小写。"""
        try:
            t = str(path or "").strip().strip('"')
            if t.startswith("\\\\?\\"):
                t = t[4:]
            t = os.path.normpath(t)
            return os.path.normcase(t)
        except Exception:
            return str(path or "").strip().lower()

    def is_target_noway_process(self, proc) -> bool:
        """仅把 NOWAY_DIR 下启动的 wxwebhook 进程识别为 noway 服务（防误杀其它副本）。
        进程 exe() 读取失败（权限/僵尸/重启瞬间）时回退查命令行路径，避免漏识别。"""
        try:
            name = (proc.name() or "").lower()
            if name not in ("wxwebhook.exe", "wxwebhook"):
                return False
            base = self._norm_win_path(NOWAY_DIR).rstrip("\\") + "\\"
            path = ""
            try:
                path = proc.exe() or ""
            except Exception:
                path = ""
            if not path:
                try:
                    cmd = proc.cmdline() or []
                    if cmd:
                        path = str(cmd[0])
                except Exception:
                    path = ""
            if not path:
                return False
            exe_dir = self._norm_win_path(os.path.dirname(os.path.abspath(path)))
            return (exe_dir + "\\").startswith(base)
        except Exception:
            return False

    @staticmethod
    def _find_port_owner_pid(port: int) -> int | None:
        """按监听端口反查占用进程 PID（psutil 不可用时返回 None）。"""
        try:
            for c in psutil.net_connections(kind="tcp"):
                if c.status == psutil.CONN_LISTEN and c.laddr and int(c.laddr.port) == int(port) and c.pid:
                    return int(c.pid)
        except Exception:
            pass
        return None

    def _iter_noway_candidate_pids(self) -> list[int]:
        my_pid = os.getpid()
        pids: list[int] = []
        try:
            for p in psutil.process_iter(["pid", "name"]):
                try:
                    pid = int(p.info["pid"])
                    if pid == my_pid:
                        continue
                    name = (p.info.get("name") or "").lower()
                    if name in ("wxwebhook.exe", "wxwebhook"):
                        pids.append(pid)
                except Exception:
                    continue
        except Exception:
            pass
        return pids

    def noway_status(self) -> tuple[bool, bool, int | None]:
        """返回 (running, listening, pid)：进程存在 / 端口可连 / 命中 PID。"""
        my_pid = os.getpid()
        with self._noway_pid_lock:
            cached_pid = self._cached_noway_pid
        pid: int | None = None
        if cached_pid and cached_pid != my_pid:
            try:
                if psutil.pid_exists(cached_pid):
                    p = psutil.Process(cached_pid)
                    if self.is_target_noway_process(p):
                        pid = cached_pid
            except Exception:
                pass
        if pid is None:
            for cand in self._iter_noway_candidate_pids():
                if cand == my_pid:
                    continue
                try:
                    p = psutil.Process(cand)
                    if self.is_target_noway_process(p):
                        pid = cand
                        break
                except Exception:
                    continue
        listening = _is_port_listening(NOWAY_PORT)
        if pid is None and listening:
            # 扫描没命中（进程刚换 PID/权限读取受限/exe() 失败）但端口有人监听：
            # 反查端口占用者，确认是 wxwebhook 就认作 noway 运行中，避免 UI 误显示未启动
            owner = self._find_port_owner_pid(NOWAY_PORT)
            if owner:
                try:
                    p = psutil.Process(owner)
                    if (p.name() or "").lower() in ("wxwebhook.exe", "wxwebhook"):
                        pid = owner
                except Exception:
                    pass
        with self._noway_pid_lock:
            self._cached_noway_pid = pid
        if pid is None:
            # 只监听到端口但认不出进程时，保守按“未识别到进程”处理（启动流程里另行判断端口占用）
            return False, listening, None
        return True, listening, pid

    def _kill_noway_processes_locked(self) -> tuple[list[int], list[int]]:
        """终止目标 noway 进程（调用方需持有 _noway_op_lock），返回 (killed, stuck)。"""
        with self._noway_pid_lock:
            cached = self._cached_noway_pid
            self._cached_noway_pid = None
        candidates = set(self._iter_noway_candidate_pids())
        if cached:
            candidates.add(cached)
        killed: list[int] = []
        stuck: list[int] = []
        for pid in sorted(candidates):
            if pid == os.getpid():
                continue
            try:
                proc = psutil.Process(pid)
                if not self.is_target_noway_process(proc):
                    continue
            except Exception:
                continue
            if self._stop_proc_gracefully(proc):
                killed.append(pid)
            else:
                stuck.append(pid)
        return killed, stuck

    def _noway_active_user_count(self) -> int | None:
        """查询 noway 当前在线账号数（拿不到返回 None）。"""
        for token in (NOWAY_ENV.get("AUTH_TOKEN"), NOWAY_ENV.get("CHAT_TOKEN")):
            if not token:
                continue
            try:
                r = requests.get(
                    f"http://127.0.0.1:{NOWAY_PORT}/api/ops/pause-state",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=2.0,
                )
            except Exception:
                return None
            if r.status_code == 200:
                try:
                    return int(r.json().get("active_users", 0))
                except Exception:
                    return None
            if r.status_code != 401:
                return None
        return None

    def _start_noway_accounts(self, timeout: float = 10.0) -> tuple[bool, str]:
        """通过 noway 的 App 命令入口显式发送「？启动」，拉起网站账号与有头浏览器。

        刚监听端口时后端可能仍在装载 dict/运行参数，短暂重试直到命令被受理。
        """
        deadline = time.time() + timeout
        last_err = "未知错误"
        while True:
            remain = deadline - time.time()
            try:
                r = requests.post(
                    f"http://127.0.0.1:{NOWAY_PORT}/api/chat/send",
                    json={"msg_type": 1, "content": "？启动"},
                    headers={
                        "Authorization": "Bearer " + str(NOWAY_ENV.get("CHAT_TOKEN") or ""),
                    },
                    timeout=max(0.8, min(3.0, remain)),
                )
            except Exception as e:
                last_err = str(e)
            else:
                if r.status_code == 200:
                    return True, ""
                last_err = f"HTTP {r.status_code}: {r.text[:120]}"
            if time.time() >= deadline:
                return False, f"触发网站账号启动失败: {last_err}"
            time.sleep(0.4)

    def _wait_noway_active_users(self, timeout: float = 12.0) -> int | None:
        """等待 `？启动` 生效（账号进入在线列表），返回最后观测到的在线数。"""
        deadline = time.time() + timeout
        last: int | None = None
        while True:
            active = self._noway_active_user_count()
            if active is not None:
                last = active
                if active > 0:
                    return active
            if time.time() >= deadline:
                return last
            time.sleep(0.5)

    def _ensure_noway_accounts_started(self, base_msg: str) -> tuple[bool, str]:
        """后端已就绪时拉起网站账号与有头浏览器（手动启动 noway 的语义）。"""
        active = self._noway_active_user_count()
        if active is not None and active > 0:
            return True, f"{base_msg}在线账号 {active} 个。"
        ok, trig_msg = self._start_noway_accounts()
        if not ok:
            if active is None:
                return True, f"{base_msg}未能确认网站账号状态（{trig_msg}）。"
            return False, f"{base_msg.rstrip('。')}，但{trig_msg}"
        active2 = self._wait_noway_active_users()
        if active2 is not None and active2 > 0:
            return True, f"{base_msg}已启动网站账号与有头浏览器，在线账号 {active2} 个。"
        return True, f"{base_msg}已触发启动网站账号与有头浏览器（账号正在启动中，请稍候）。"

    def _start_noway_blocking(self, start_accounts: bool = False) -> tuple[bool, str]:
        """启动 noway（调用方需持有 _noway_op_lock）。返回 (是否成功, 说明)。

        start_accounts=True 仅用于用户在控制台手动点击「启动 noway」：后端就绪后
        显式发「？启动」拉起网站账号与有头浏览器（LOCAL_TEST=true）。
        随转发自动启动走默认 False，不自动拉起网站账号。
        """
        running, listening, pid = self.noway_status()
        if running and listening:
            if start_accounts:
                return self._ensure_noway_accounts_started(
                    f"noway 已在运行 (PID {pid})，"
                )
            return True, f"noway 已在运行 (PID {pid})，监听端口 {NOWAY_PORT}。"
        if not running and listening:
            # 端口已被监听但认不出进程（如以其它副本/权限启动）：直接视为在运行，避免再拉起撞端口
            owner = self._find_port_owner_pid(NOWAY_PORT)
            owner_txt = f"PID {owner}" if owner else "未知进程"
            if start_accounts:
                return self._ensure_noway_accounts_started(
                    f"noway 已在运行（端口 {NOWAY_PORT} 已被监听，{owner_txt}），"
                )
            return True, (
                f"noway 已在运行（端口 {NOWAY_PORT} 已被监听，{owner_txt}），未重复启动。"
            )
        if running and not listening:
            # 进程在但端口未监听：按 start_all.ps1 口径先清掉残留再重拉
            self._kill_noway_processes_locked()
            time.sleep(0.4)

        exe = self._resolve_noway_exe()
        if not exe:
            tried = "\n".join(f"  {p}" for p in NOWAY_EXE_CANDIDATES)
            return False, (
                f"未找到 noway 可执行文件，已尝试：\n{tried}\n"
                f"请先在 noway 目录执行 cargo build 后重试。"
            )

        env = os.environ.copy()
        env.update(NOWAY_ENV)
        # 网站账号由控制台显式触发（手动启动）或保持不拉起（随转发自动启动），
        # 避免 after_start 与「？启动」双触发重复拉起浏览器。
        env["AUTO_START_ON_BOOT"] = "0"
        try:
            os.makedirs(os.path.dirname(NOWAY_STDOUT), exist_ok=True)
        except Exception as e:
            return False, f"创建 noway 日志目录失败: {e}"

        try:
            out_f = open(NOWAY_STDOUT, "ab")
            err_f = open(NOWAY_STDERR, "ab")
        except Exception as e:
            return False, f"打开 noway 日志文件失败: {e}"

        try:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            banner = f"\n===== [{stamp}] 控制台启动 noway =====\n".encode("utf-8")
            out_f.write(banner)
            out_f.flush()
            proc = subprocess.Popen(
                [exe],
                cwd=NOWAY_DIR,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out_f,
                stderr=err_f,
                creationflags=subprocess.CREATE_NO_WINDOW
                | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        except Exception as e:
            return False, f"启动 noway 进程失败: {e}"
        finally:
            try:
                out_f.close()
            except Exception:
                pass
            try:
                err_f.close()
            except Exception:
                pass

        deadline = time.time() + NOWAY_START_TIMEOUT
        while time.time() < deadline:
            if proc.poll() is not None:
                # 新进程刚退但端口已在监听（比如残留旧实例恰好接管/同时被拉起）：按已运行处理
                if _is_port_listening(NOWAY_PORT, timeout=0.3):
                    owner = self._find_port_owner_pid(NOWAY_PORT)
                    if owner:
                        with self._noway_pid_lock:
                            self._cached_noway_pid = owner
                    return True, (
                        f"noway 已在运行（端口 {NOWAY_PORT} 已监听"
                        f"{'，PID ' + str(owner) if owner else ''}），新进程退出未影响服务。"
                    )
                # 错误信息通常在 stdout（tracing）或 stderr（anyhow Error:），两边都回显
                tail_err = _read_file_tail(NOWAY_STDERR)
                tail_out = _read_file_tail(NOWAY_STDOUT)
                hint = ""
                if tail_out:
                    hint += f"\n最近输出：\n{tail_out}"
                if tail_err:
                    hint += f"\n错误输出：\n{tail_err}"
                return False, (
                    f"noway 进程启动后立即退出（返回码 {proc.returncode}）。{hint}"
                )
            if _is_port_listening(NOWAY_PORT, timeout=0.2):
                with self._noway_pid_lock:
                    self._cached_noway_pid = proc.pid
                if start_accounts:
                    return self._ensure_noway_accounts_started(
                        f"noway 服务已启动 (PID {proc.pid})，监听端口 {NOWAY_PORT}，"
                    )
                return True, f"noway 服务已启动 (PID {proc.pid})，监听端口 {NOWAY_PORT}。"
            time.sleep(0.25)

        tail = _read_file_tail(NOWAY_STDERR)
        hint = f"\n错误输出：\n{tail}" if tail else ""
        return False, (
            f"noway 启动后 {NOWAY_START_TIMEOUT:.0f} 秒内端口 {NOWAY_PORT} 未监听。\n"
            f"错误日志：{NOWAY_STDERR}{hint}"
        )

    def _stop_noway_blocking(self) -> tuple[bool, str]:
        """停止 noway（调用方需持有 _noway_op_lock）。返回 (是否成功, 说明)。"""
        killed, stuck = self._kill_noway_processes_locked()
        if stuck:
            stuck_str = ", ".join(str(p) for p in stuck)
            return False, (
                f"noway 进程 (PID {stuck_str}) 未能终止（可能以更高权限运行），"
                f"请以管理员身份重试或手动结束进程。"
            )
        if not killed:
            return True, "当前没有正在运行的 noway 服务。"
        deadline = time.time() + 5.0
        while time.time() < deadline and _is_port_listening(NOWAY_PORT, timeout=0.15):
            time.sleep(0.15)
        killed_str = ", ".join(str(p) for p in killed)
        return True, f"已停止 noway 服务 (PID {killed_str})。"

    def _set_noway_buttons_enabled(self, enabled: bool):
        self.homePage.btnStartNoway.setEnabled(enabled)
        self.homePage.btnStopNoway.setEnabled(enabled)

    def _on_noway_action_finished(self, level: str, title: str, content: str):
        self._noway_action_busy = False
        self._set_noway_buttons_enabled(True)
        # 服务启停后后台页面可能连不上/已恢复：重载内嵌网页（含聊天审查页）
        for _page in (self.nowayPage, self.chatReviewPage):
            try:
                _page.reload_web()
            except Exception:
                pass
        if level == "success":
            self._toast_success(title, content)
        elif level == "info":
            self._toast_info(title, content)
        else:
            self._alert_error(title, content)

    def start_noway(self):
        if self._noway_action_busy:
            return
        self._noway_action_busy = True
        self._set_noway_buttons_enabled(False)

        def _worker():
            msg = None
            try:
                if not self._noway_op_lock.acquire(timeout=30):
                    msg = ("info", "请稍候", "noway 正在执行其它操作，请稍候再试。")
                else:
                    try:
                        ok, content = self._start_noway_blocking(start_accounts=True)
                    finally:
                        self._noway_op_lock.release()
                    if ok:
                        if content.startswith("noway 已在运行") or content.startswith("noway 服务已在运行"):
                            msg = ("info", "noway 已在运行", content)
                        else:
                            msg = ("success", "noway 已启动", content)
                    else:
                        msg = ("error", "启动 noway 失败", content)
            except Exception as e:
                msg = ("error", "启动 noway 失败", f"启动 noway 时出错: {e}")

            if self.is_monitoring:
                try:
                    self._signals.nowayActionFinished.emit(*msg)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def stop_noway(self):
        if self._noway_action_busy:
            return
        self._noway_action_busy = True
        self._set_noway_buttons_enabled(False)

        def _worker():
            msg = None
            try:
                if not self._noway_op_lock.acquire(timeout=30):
                    msg = ("info", "请稍候", "noway 正在执行其它操作，请稍候再试。")
                else:
                    try:
                        ok, content = self._stop_noway_blocking()
                    finally:
                        self._noway_op_lock.release()
                    if ok:
                        if content.startswith("当前没有正在运行"):
                            msg = ("info", "noway 未运行", content)
                        else:
                            msg = ("info", "noway 已停止", content)
                    else:
                        msg = ("error", "停止 noway 受阻", content)
            except Exception as e:
                msg = ("error", "停止 noway 失败", f"停止 noway 时出错: {e}")

            if self.is_monitoring:
                try:
                    self._signals.nowayActionFinished.emit(*msg)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def _auto_ensure_bot_running(self):
        """转发守护进程常驻：控制中心启动后自动拉起（已在运行则不重复启动）。"""
        if self._bot_user_stopped or self._bot_action_busy:
            return
        try:
            running, _ = self.is_bot_running()
        except Exception:
            running = False
        if not running:
            self.start_bot()
        else:
            # 进程在但微信被最小化（转发暂停）：自动切到离屏空间恢复转发
            self._try_auto_resume_minimized()

    def _try_auto_resume_minimized(self) -> bool:
        """转发运行中微信被最小化时，自动移入离屏空间以恢复后台转发（常驻运行）。"""
        try:
            hwnd, _ = get_wechat_hwnd(force_refresh=True)
            if not hwnd or not bool(user32.IsIconic(hwnd)):
                return False
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            self._move_wechat_offscreen(hwnd, rect=rect, is_iconic=True)
            return True
        except Exception:
            return False

    def start_bot(self):
        if self._bot_action_busy:
            return
        self._bot_user_stopped = False
        self._bot_down_ticks = 0
        self._bot_auto_retry_after = 0.0
        self._bot_action_busy = True
        self._set_bot_buttons_enabled(False)
        self.save_ui_to_config(show_msg=False)
        auto_start_noway = bool(self.homePage.chkAutoStartNoway.isChecked())

        # 方案 B：点击启动时只要微信尚未处于离屏空间（无论是最小化还是在桌面显示），
        # 就自动将其移入离屏，使后台守护进程拉起后立即恢复全速转发（仅在点击启动这一刻执行一次）。
        auto_offscreened = False
        try:
            wx_hwnd, _ = get_wechat_hwnd(force_refresh=True)
            if wx_hwnd:
                wx_rect = wintypes.RECT()
                user32.GetWindowRect(wx_hwnd, ctypes.byref(wx_rect))
                wx_iconic = bool(user32.IsIconic(wx_hwnd))
                # 已离屏则跳过重复移动；其余情况（最小化 / 桌面显示）一律自动移入离屏
                if wx_iconic or not _is_rect_offscreen(wx_rect):
                    self._move_wechat_offscreen(
                        wx_hwnd, rect=wx_rect, is_iconic=wx_iconic
                    )
                    auto_offscreened = True
        except Exception:
            auto_offscreened = False

        def _worker():
            com_hr = _ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
            try:
                # noway 是转发链路后端（127.0.0.1:6656）：勾选「随转发自动启动」时先确保它在跑
                if auto_start_noway:
                    if not self._noway_op_lock.acquire(timeout=30):
                        raise _NowayAutoStartError("noway 正在执行其它操作，请稍候再试。")
                    try:
                        noway_ok, noway_msg = self._start_noway_blocking()
                    finally:
                        self._noway_op_lock.release()
                    if not noway_ok:
                        raise _NowayAutoStartError(noway_msg)
                self.kill_bot_processes()
                time.sleep(0.3)

                SW_HIDE = 0
                bot_exe = os.path.join(WORKSPACE_DIR, "wechat_ai_bot_dev.exe")
                if not os.path.exists(bot_exe):
                    bot_exe = os.path.join(WORKSPACE_DIR, "wechat_ai_bot.exe")
                if os.path.exists(bot_exe):
                    ret = int(
                        _shell32.ShellExecuteW(
                            None, "open", bot_exe, None, WORKSPACE_DIR, SW_HIDE
                        )
                        or 0
                    )
                elif getattr(sys, "frozen", False):
                    raise FileNotFoundError(
                        "未找到后台守护程序 wechat_ai_bot_dev.exe（打包目录不完整），无法启动！"
                    )
                else:
                    if not os.path.exists(BOT_SCRIPT):
                        raise FileNotFoundError(f"未找到后台脚本：{BOT_SCRIPT}")
                    # 直接用 sys.executable 在 uv 托管环境下是基础解释器（非 .venv 入口），
                    # 新进程缺少 venv site-packages，会在导入 PySide/RapidOCR 时静默退出，
                    # 被误判成“进程拉起后很快退出”（17:44 实测）。优先使用项目 .venv 的
                    # pythonw 入口，保证新进程继承完整 venv 依赖；缺失时才退回 sys.executable。
                    venv_pyw = os.path.join(WORKSPACE_DIR, ".venv", "Scripts", "pythonw.exe")
                    if os.path.exists(venv_pyw):
                        launch_exe = venv_pyw
                    else:
                        py_exe = sys.executable
                        pyw_exe = re.sub(
                            r"python\.exe$", "pythonw.exe", py_exe, flags=re.IGNORECASE
                        )
                        launch_exe = pyw_exe if os.path.exists(pyw_exe) else py_exe
                    ret = int(
                        _shell32.ShellExecuteW(
                            None,
                            "open",
                            launch_exe,
                            f'"{BOT_SCRIPT}"',
                            WORKSPACE_DIR,
                            SW_HIDE,
                        )
                        or 0
                    )

                if ret > 32:
                    alive = False
                    # Python 冷启动要加载 NumPy/RapidOCR 等重型依赖，实测 2~3 秒才写入 pid 文件；
                    # 原来只等 1.5 秒会把正常启动误报成“进程拉起后很快退出”（17:44 实测）。
                    for _ in range(60):  # 最长等待 ~9 秒
                        time.sleep(0.15)
                        running, _ = self.is_bot_running()
                        if running:
                            alive = True
                            break
                    if alive:
                        if auto_offscreened:
                            msg = (
                                "success",
                                "启动成功",
                                "微信已自动移入离屏空间，消息转发守护进程已在后台静默启动！",
                            )
                        else:
                            msg = (
                                "success",
                                "启动成功",
                                "微信消息转发守护进程已在后台静默启动（无黑框模式）！",
                            )
                    else:
                        msg = (
                            "error",
                            "启动异常",
                            "进程拉起后很快退出，请点击“打开日志文件”排查是否缺少依赖或环境异常。",
                        )
                else:
                    msg = ("error", "启动失败", f"启动守护进程失败，系统返回码: {ret}")
            except _NowayAutoStartError as e:
                msg = ("error", "noway 启动失败，转发未启动", str(e))
            except Exception as e:
                msg = ("error", "启动失败", f"启动守护进程时出错: {e}")
            finally:
                if com_hr in (0, 1):
                    _ole32.CoUninitialize()

            if self.is_monitoring:
                try:
                    self._signals.botActionFinished.emit(*msg)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def stop_bot(self):
        if self._bot_action_busy:
            return
        self._bot_user_stopped = True
        self._bot_down_ticks = 0
        self._bot_action_busy = True
        self._set_bot_buttons_enabled(False)

        def _worker():
            try:
                self.kill_bot_processes()
                time.sleep(0.3)
                still_running, pid = self.is_bot_running()
                if still_running:
                    msg = (
                        "error",
                        "停止受阻",
                        f"后台进程 (PID {pid}) 未能终止（可能以更高权限运行），请以管理员身份重试或手动结束进程。",
                    )
                else:
                    # 停止守护 = 直接从离屏状态释放，把微信还原回启动前的桌面位置（不置顶不抢焦点）
                    restored = None
                    try:
                        restored = self._restore_wechat_from_offscreen(
                            bring_to_front=False, update_ui=False
                        )
                    except Exception:
                        restored = None
                    if restored:
                        msg = (
                            "info",
                            "已停止",
                            "已停止所有后台守护进程，并已将微信还原回桌面原位置。",
                        )
                    else:
                        msg = ("info", "已停止", "已停止所有消息转发后台守护进程。")
            except Exception as e:
                msg = ("error", "错误", f"停止失败: {e}")

            if self.is_monitoring:
                try:
                    self._signals.botActionFinished.emit(*msg)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def restart_bot(self):
        self._bot_user_stopped = False
        self.start_bot()

    def _move_wechat_offscreen(self, hwnd, rect=None, is_iconic=None):
        """把微信窗口移入离屏隐形空间 (兼容最小化态：先 SW_RESTORE 恢复渲染再移动)。

        返回 (off_x, off_y, w, h) 表示最终的离屏坐标与尺寸。
        """
        if rect is None:
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if is_iconic is None:
            is_iconic = bool(user32.IsIconic(hwnd))

        if not is_iconic and not _is_rect_offscreen(rect):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w >= 400 and h >= 300:
                self.config_data["saved_window_rect"] = [
                    int(rect.left),
                    int(rect.top),
                    int(w),
                    int(h),
                ]
                self.save_config()
        elif is_iconic:
            norm_rect = get_wechat_normal_rect(hwnd)
            if norm_rect:
                self.config_data["saved_window_rect"] = norm_rect
                self.save_config()

        _, _, w, h = self._sanitize_window_rect(
            self.config_data.get("saved_window_rect")
        )
        off_x, off_y = _compute_offscreen_origin(w, h)

        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetWindowPos(hwnd, 0, off_x, off_y, w, h, 0x0040 | 0x0010)

        if is_iconic:
            # 最小化状态下 SW_RESTORE + SetWindowPos 会被 Qt5 异步还原流程打断，
            # 沉降一小段时间后复查一次，确保微信真的落入离屏隐形空间。
            time.sleep(0.06)
            chk = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(chk))
            if user32.IsIconic(hwnd) or not _is_rect_offscreen(chk):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE 再来一次
                user32.SetWindowPos(hwnd, 0, off_x, off_y, w, h, 0x0040 | 0x0010)

        self._last_ui_offscreen = True
        self.homePage.btnHideWx.setText("召唤微信回桌面")
        self.homePage.btnHideWx.setIconName("view")
        return off_x, off_y, w, h

    def _restore_wechat_from_offscreen(self, bring_to_front: bool = False, update_ui: bool = True):
        """把处于离屏状态的微信还原回启动前的桌面位置。

        bring_to_front=False（停止守护 / 退出释放）：仅静默还原位置，不置顶不抢焦点。
        bring_to_front=True（召唤微信回桌面）：还原位置的同时置于所有窗口最顶层并激活。
        不在离屏状态时返回 None。
        """
        hwnd, _ = get_wechat_hwnd()
        if not hwnd:
            return None
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if bool(user32.IsIconic(hwnd)) or not _is_rect_offscreen(rect):
            return None

        x, y, w, h = self._sanitize_window_rect(
            self.config_data.get("saved_window_rect")
        )

        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if bring_to_front:
            # 召唤微信回桌面：还原位置 + 瞬时置顶 + 夺取焦点
            user32.SetWindowPos(hwnd, -1, x, y, w, h, 0x0040)  # HWND_TOPMOST | SWP_SHOWWINDOW
            user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0003)  # HWND_NOTOPMOST | SWP_NOSIZE | SWP_NOMOVE
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
        else:
            # 停止守护 / 退出：仅释放回原位置，保留 SWP_NOACTIVATE 不抢当前焦点
            user32.SetWindowPos(hwnd, 0, x, y, w, h, 0x0040 | 0x0010)

        if update_ui:
            self._last_ui_offscreen = False
            self.homePage.btnHideWx.setText("隐藏微信至离屏")
            self.homePage.btnHideWx.setIconName("hide")
        return x, y, w, h

    def toggle_offscreen_wechat(self):
        try:
            hwnd, _ = get_wechat_hwnd()
            if not hwnd:
                self._toast_warning("提示", "未检测到微信窗口！请先登录打开微信。")
                return
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            is_iconic = bool(user32.IsIconic(hwnd))
            is_truly_offscreen = (not is_iconic) and _is_rect_offscreen(rect)

            if is_truly_offscreen:
                restored = self._restore_wechat_from_offscreen(
                    bring_to_front=True, update_ui=True
                )
                if restored:
                    x, y, w, h = restored
                    self._toast_success(
                        "已召回微信", f"已还原到桌面最前端 ({x}, {y})，尺寸 {w}x{h}"
                    )
                else:
                    self._toast_warning("提示", "未检测到处于离屏状态的微信窗口！")
            else:
                self._move_wechat_offscreen(hwnd, rect=rect, is_iconic=is_iconic)
                self._toast_success(
                    "已隐藏至离屏",
                    "微信已移入离屏隐形空间，桌面零占位，后台转发守护进程依然全速运行！",
                )
        except Exception as e:
            self._alert_error("错误", f"切换离屏状态失败: {e}")

    @staticmethod
    def _decode_log_raw(raw: bytes) -> tuple[str, int]:
        """UTF-8 解码一块日志字节；若末尾切在多字节字符中间，回退残缺字节数。
        返回 (文本, 回退字节数)。"""
        trim = 0
        while raw and trim < 3:
            try:
                return raw.decode("utf-8"), trim
            except UnicodeDecodeError as ue:
                if ue.start >= len(raw) - 3:
                    cut = len(raw) - ue.start
                    raw = raw[:ue.start]
                    if not raw:
                        return "", trim + cut
                    trim += cut
                else:
                    return raw.decode("utf-8", errors="ignore"), trim
        if not raw:
            return "", trim
        return raw.decode("utf-8", errors="ignore"), trim

    def _on_log_source_toggled(self, checked: bool):
        """在“转发机器人日志”与“noway 日志”间切换；立即加载对应日志尾部并继续跟随。"""
        show_noway = bool(checked)
        path = NOWAY_STDOUT if show_noway else LOG_FILE
        text = ""
        with self._log_lock:
            self._log_source = "noway" if show_noway else "bot"
            self._log_gen += 1
            try:
                size = os.path.getsize(path) if os.path.exists(path) else 0
            except OSError:
                size = 0
            start = max(0, size - MAX_LOG_READ_BYTES)
            if start > 0:
                try:
                    with open(path, "rb") as f:
                        f.seek(start)
                        f.readline()  # 跳过被切半的首行，从完整行开始
                        start = f.tell()
                except Exception:
                    pass
            end_pos = start
            try:
                if size > start:
                    with open(path, "rb") as f:
                        f.seek(start)
                        raw = f.read(MAX_LOG_READ_BYTES)
                        end_pos = f.tell()
                    text, trim = self._decode_log_raw(raw)
                    end_pos = max(0, end_pos - trim)
            except Exception:
                text = ""
            if show_noway:
                self.noway_log_pos = max(start, end_pos)
                text = _strip_ansi_text(text)
            else:
                self.log_pos = max(start, end_pos)
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.homePage.txtLog.clear()
        if text:
            txt = self.homePage.txtLog
            txt.setPlainText(text)
            if self.homePage.chkAutoScroll.isChecked():
                txt.moveCursor(QTextCursor.End)

    def clear_logs(self):
        try:
            if getattr(self, "_log_source", "bot") == "noway":
                # noway 日志文件由 noway 进程持续追加，这里只清空面板并跳到当前文件尾，不改动文件
                with self._log_lock:
                    self._log_gen += 1
                    try:
                        self.noway_log_pos = os.path.getsize(NOWAY_STDOUT)
                    except OSError:
                        self.noway_log_pos = 0
                self.homePage.txtLog.clear()
                return
            with self._log_lock:
                with open(LOG_FILE, "w", encoding="utf-8") as f:
                    f.write("")
                self.log_pos = 0
                self._log_gen += 1
            self.homePage.txtLog.clear()
        except Exception as e:
            self._alert_error("清空失败", f"无法清空日志文件（可能正被占用）: {e}")

    def open_log_file(self):
        path = NOWAY_STDOUT if getattr(self, "_log_source", "bot") == "noway" else LOG_FILE
        if not os.path.exists(path):
            self._toast_info("提示", "暂无日志文件。")
            return
        try:
            os.startfile(path)
        except OSError:
            try:
                subprocess.Popen(["notepad.exe", path])
            except Exception as e:
                self._alert_error("错误", f"打开日志文件失败: {e}")
        except Exception as e:
            self._alert_error("错误", f"打开日志文件失败: {e}")

    def create_desktop_shortcut(self):
        try:
            shortcut_name = (
                "微信消息转发.lnk"
                if getattr(sys, "frozen", False)
                else "微信消息转发_开发版.lnk"
            )
            exe_path = ""
            if getattr(sys, "frozen", False):
                exe_path = sys.executable
            else:
                for cand in (
                    "微信AI自动回复.exe",
                    "微信AI回复(开发版).exe",
                    "微信AI控制中心.exe",
                ):
                    p = os.path.join(WORKSPACE_DIR, cand)
                    if os.path.exists(p):
                        exe_path = p
                        break

            gui_script = os.path.join(WORKSPACE_DIR, "wechat_bot_gui_dev.py")
            ico_path = self._resolve_icon_path()

            if exe_path:
                target = exe_path
                args = ""
                icon = f"{exe_path},0"
            else:
                py_exe = sys.executable
                pyw_exe = re.sub(
                    r"python\.exe$", "pythonw.exe", py_exe, flags=re.IGNORECASE
                )
                target = pyw_exe if os.path.exists(pyw_exe) else py_exe
                args = f'"{gui_script}"'
                icon = ico_path if ico_path else f"{target},0"

            created_via_com = False
            try:
                import win32com.client

                shell = win32com.client.Dispatch("WScript.Shell")
                desktop = shell.SpecialFolders("Desktop") or os.path.join(
                    os.path.expanduser("~"), "Desktop"
                )
                shortcut_path = os.path.join(desktop, shortcut_name)
                sc = shell.CreateShortcut(shortcut_path)
                sc.TargetPath = target
                sc.Arguments = args
                sc.WorkingDirectory = WORKSPACE_DIR
                sc.IconLocation = icon
                sc.Description = "微信消息转发 · 控制中心"
                sc.Save()
                created_via_com = True
            except Exception:
                pass

            if not created_via_com:
                vbs_args = '"' + args.replace('"', '""') + '"'
                vbs_content = (
                    'Set WshShell = CreateObject("WScript.Shell")\n'
                    'DesktopPath = WshShell.SpecialFolders("Desktop")\n'
                    f'Set oShortcut = WshShell.CreateShortcut(DesktopPath & "\\{shortcut_name}")\n'
                    f'oShortcut.TargetPath = "{target}"\n'
                    f"oShortcut.Arguments = {vbs_args}\n"
                    f'oShortcut.WorkingDirectory = "{WORKSPACE_DIR}"\n'
                    f'oShortcut.IconLocation = "{icon}"\n'
                    'oShortcut.Description = "微信消息转发 · 控制中心"\n'
                    "oShortcut.Save\n"
                )
                tmp_vbs = os.path.join(tempfile.gettempdir(), "_tmp_sc.vbs")
                with open(tmp_vbs, "w", encoding="gbk", errors="ignore") as f:
                    f.write(vbs_content)
                proc = subprocess.run(
                    ["cscript", "//nologo", tmp_vbs],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    check=False,
                )
                if os.path.exists(tmp_vbs):
                    try:
                        os.remove(tmp_vbs)
                    except Exception:
                        pass
                if proc.returncode != 0:
                    raise RuntimeError(f"cscript 退出码: {proc.returncode}")

            self._toast_success(
                "快捷方式已创建",
                f"已在桌面生成：{shortcut_name}",
            )
        except Exception as e:
            self._alert_error("错误", f"创建快捷方式失败: {e}")

    # ------------------------------------------------------------------
    # Background monitor loop
    # ------------------------------------------------------------------
    def start_background_monitors(self):
        def monitor_loop():
            tick = 0
            while self.is_monitoring:
                wx_offscreen = False
                is_iconic = False
                try:
                    hwnd, ver = get_wechat_hwnd(force_refresh=(tick % 10 == 0))
                    if hwnd:
                        rect = wintypes.RECT()
                        user32.GetWindowRect(hwnd, ctypes.byref(rect))
                        is_iconic = bool(user32.IsIconic(hwnd))
                        wx_offscreen = (not is_iconic) and _is_rect_offscreen(rect)
                        wx_text = f"🟢 正常连接 (WeChat {ver}.x, HWND: {hwnd})"
                        wx_color = "#107c41"
                    else:
                        wx_text = "🔴 未检测到窗口 (请先登录打开微信)"
                        wx_color = "#d83b01"
                except Exception:
                    wx_text = "⚪ 检测中..."
                    wx_color = "#777777"

                try:
                    running, pid = self.is_bot_running()
                    if running:
                        if hwnd and is_iconic:
                            # 转发运行期间微信被最小化：暂缓抓图，明确告知恢复方式
                            bot_text = f"🟡 已暂停 (PID: {pid} · 微信已最小化)"
                            bot_color = "#c27803"
                        else:
                            bot_text = f"🟢 正在运行 (PID: {pid})"
                            bot_color = "#107c41"
                    else:
                        bot_text = "⚪ 未启动（请将左侧消息列表滑至顶层，防漏识别）"
                        bot_color = "#777777"
                except Exception:
                    bot_text = "⚪ 检测中..."
                    bot_color = "#777777"

                try:
                    nw_running, nw_listening, nw_pid = self.noway_status()
                    if nw_running and nw_listening:
                        noway_text = f"🟢 正在运行 (PID: {nw_pid} · 端口 {NOWAY_PORT})"
                        noway_color = "#107c41"
                    elif nw_running:
                        noway_text = f"🟡 进程已起，端口 {NOWAY_PORT} 等待监听…"
                        noway_color = "#c27803"
                    else:
                        noway_text = "⚪ 未启动"
                        noway_color = "#777777"
                except Exception:
                    noway_text = "⚪ 检测中..."
                    noway_color = "#777777"

                new_logs = ""
                log_gen = self._log_gen
                try:
                    with self._log_lock:
                        log_gen = self._log_gen
                        source = self._log_source
                        log_path = NOWAY_STDOUT if source == "noway" else LOG_FILE
                        if os.path.exists(log_path):
                            file_size = os.path.getsize(log_path)
                            pos = self.noway_log_pos if source == "noway" else self.log_pos
                            if file_size < pos:
                                pos = 0
                                if source == "noway":
                                    self.noway_log_pos = 0
                                else:
                                    self.log_pos = 0
                            if file_size > pos:
                                with open(log_path, "rb") as f:
                                    if file_size - pos > MAX_LOG_READ_BYTES:
                                        f.seek(file_size - MAX_LOG_READ_BYTES)
                                        f.readline()  # align to next full line boundary
                                    else:
                                        f.seek(pos)
                                    raw = f.read(MAX_LOG_READ_BYTES)
                                    end_pos = f.tell()
                                text, trim = self._decode_log_raw(raw)
                                new_pos = max(0, end_pos - trim)
                                if source == "noway":
                                    self.noway_log_pos = new_pos
                                    new_logs = _strip_ansi_text(text)
                                else:
                                    self.log_pos = new_pos
                                    new_logs = text
                                new_logs = new_logs.replace("\r\n", "\n").replace("\r", "\n")
                except Exception:
                    pass

                if not self.is_monitoring:
                    break
                try:
                    self._signals.monitorUpdated.emit(
                        wx_text,
                        wx_color,
                        bot_text,
                        bot_color,
                        noway_text,
                        noway_color,
                        new_logs,
                        wx_offscreen,
                        log_gen,
                    )
                except Exception:
                    pass
                tick += 1
                time.sleep(1.5)

        threading.Thread(target=monitor_loop, daemon=True).start()

    def _apply_monitor_state(
        self,
        wx_text: str,
        wx_color: str,
        bot_text: str,
        bot_color: str,
        noway_text: str,
        noway_color: str,
        new_logs: str,
        wx_offscreen: bool,
        log_gen: int = 0,
    ):
        color_pairs = {
            "#107c41": ("#107c41", "#34d399"),
            "#d83b01": ("#d83b01", "#fb923c"),
            "#c27803": ("#b45309", "#fbbf24"),
            "#777777": ("#6b7280", "#9ca3af"),
        }

        wx_state = (wx_text, wx_color)
        if wx_state != self._last_ui_wx:
            self._last_ui_wx = wx_state
            wx_l, wx_d = color_pairs.get(wx_color, (wx_color, wx_color))
            self.homePage.lblWxStatus.setText(wx_text)
            self.homePage.lblWxStatus.setTextColor(wx_l, wx_d)

        bot_state = (bot_text, bot_color)
        if bot_state != self._last_ui_bot:
            self._last_ui_bot = bot_state
            bot_l, bot_d = color_pairs.get(bot_color, (bot_color, bot_color))
            self.homePage.lblBotStatus.setText(bot_text)
            self.homePage.lblBotStatus.setTextColor(bot_l, bot_d)

        # 常驻看护：守护进程非用户主动停止却退出了，自动重新拉起（失败后退避 30s）
        if (
            bot_color == "#777777"
            and bot_text.startswith("⚪ 未启动")
            and not self._bot_user_stopped
            and not self._bot_action_busy
        ):
            if time.time() >= self._bot_auto_retry_after:
                self._bot_down_ticks += 1
                if self._bot_down_ticks >= 2:
                    self._bot_down_ticks = 0
                    self.start_bot()
        else:
            self._bot_down_ticks = 0
            # 悬停提示按当前状态同步（完整说明在 ToolTip 中，不占用单行卡片空间）
            try:
                if bot_color == "#777777" and bot_text.startswith("⚪ 未启动"):
                    self.homePage.lblBotStatus.setToolTip(
                        "启动前请将微信左侧消息列表滑至顶层，防止消息识别不到"
                    )
                elif bot_color == "#c27803":
                    self.homePage.lblBotStatus.setToolTip(
                        "微信已被最小化，转发守护进程暂缓抓图；还原窗口或点击「隐藏微信至离屏」即可恢复。"
                    )
                else:
                    self.homePage.lblBotStatus.setToolTip("")
            except Exception:
                pass

        noway_state = (noway_text, noway_color)
        if noway_state != self._last_ui_noway:
            self._last_ui_noway = noway_state
            noway_l, noway_d = color_pairs.get(noway_color, (noway_color, noway_color))
            self.homePage.lblNowayStatus.setText(noway_text)
            self.homePage.lblNowayStatus.setTextColor(noway_l, noway_d)

        # noway 服务：启动后只显示「暂停 noway」，未启动时才显示「启动 noway」
        nw_running = noway_text.startswith("🟢") or noway_text.startswith("🟡")
        if nw_running != self._last_noway_running:
            self._last_noway_running = nw_running
            self.homePage.btnStartNoway.setVisible(not nw_running)
            self.homePage.btnStopNoway.setVisible(nw_running)

        # 边沿触发：转发运行期间微信刚被最小化时弹一次提示，持续最小化不重复弹窗
        is_paused_iconic = (bot_color == "#c27803")
        if is_paused_iconic and not self._bot_action_busy:
            now = time.time()
            if now - self._last_auto_resume_ts >= 3.0:
                self._last_auto_resume_ts = now
                if self._try_auto_resume_minimized():
                    try:
                        self._toast_info(
                            "已自动恢复转发",
                            "微信窗口被最小化，已自动移入离屏空间，后台转发继续运行。",
                        )
                    except Exception:
                        pass
        self._last_bot_iconic_paused = is_paused_iconic

        if wx_offscreen != self._last_ui_offscreen:
            self._last_ui_offscreen = wx_offscreen
            if wx_offscreen:
                self.homePage.btnHideWx.setText("召唤微信回桌面")
                self.homePage.btnHideWx.setIconName("view")
            else:
                self.homePage.btnHideWx.setText("隐藏微信至离屏")
                self.homePage.btnHideWx.setIconName("hide")

        if new_logs and log_gen == self._log_gen:
            txt = self.homePage.txtLog
            cursor = txt.textCursor()
            cursor.movePosition(QTextCursor.End)
            cursor.insertText(new_logs)
            if self.homePage.chkAutoScroll.isChecked():
                txt.moveCursor(QTextCursor.End)
                txt.ensureCursorVisible()


_GUI_MUTEX_HANDLE = None


def _acquire_gui_single_instance() -> bool:
    """基于工作目录哈希创建 Windows Named Mutex，防止双击多开多个控制中心并发写配置。"""
    global _GUI_MUTEX_HANDLE
    try:
        dir_hash = hashlib.md5(
            os.path.normcase(os.path.abspath(WORKSPACE_DIR)).encode("utf-8")
        ).hexdigest()[:12]
        mutex_name = f"Local\\WeChatBotGUI_PureQt_{dir_hash}"
        handle = _kernel32.CreateMutexW(None, False, mutex_name)
        if handle and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            _kernel32.CloseHandle(handle)
            return False
        _GUI_MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


if __name__ == "__main__":
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    # QtWebEngine（noway 后台内嵌页）要求：必须在创建 QApplication 之前设置
    # AA_ShareOpenGLContexts，否则加载网页时会直接 abort。
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    theme_manager.init_auto_theme()
    if not _acquire_gui_single_instance():
        dlg = ConfirmDialog(
            "控制中心已在运行",
            "检测到当前目录的微信转发控制中心已经打开，请勿重复启动。",
            ok_text="我知道了",
            show_cancel=False,
        )
        dlg.exec()
        dlg.deleteLater()
        sys.exit(0)
    win = WeChatBotGUI()
    win.show()
    sys.exit(app.exec())
