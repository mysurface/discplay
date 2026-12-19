"""Deskland-style Windows desktop docking for DiscPlay (ctypes, no extra packages).

Replicates the attach method that Deskland's DesktopHost.cs uses on this PC
(host.log: "24H2+：Progman 的分层子窗口，位于图标层之下"):

Windows 11 24H2+ "raised desktop" (SHELLDLL_DefView is a direct child of Progman):
  * Progman is asked once to create its wallpaper WorkerW (message 0x052C, wParam 0xD, lParam 1).
  * The DiscPlay window becomes a *layered* child of Progman (WS_EX_LAYERED, alpha 255),
    placed directly below SHELLDLL_DefView (the icon layer) and above the system
    wallpaper WorkerW, which is pushed to the bottom. Progman has WS_EX_NOREDIRECTIONBITMAP,
    so an ordinary (non-layered) child would not be drawn.
  * A WinEvent hook on Explorer plus a light timer keep that z-order when Explorer
    rebuilds or reorders the wallpaper layer (e.g. wallpaper slideshow, Win+D).

Older Windows (icon layer inside a top-level WorkerW):
  * classic method: the window becomes a child of the top-level WorkerW that sits
    directly behind the WorkerW holding SHELLDLL_DefView.

Exit / detach: unparent, restore the saved styles, and RedrawWindow the old parent
(RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW) so no stale frame stays.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes
from typing import Any, Callable

if sys.platform != "win32":  # pragma: no cover
    raise ImportError("desktop_host only works on Windows")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------------------------------------------------------------- constants
GWL_STYLE = -16
GWL_EXSTYLE = -20

WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_POPUP = 0x80000000
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000

WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
LWA_ALPHA = 0x2

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
HWND_BOTTOM = 1
GW_HWNDNEXT = 2

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4

WM_CLOSE = 0x0010
WM_NULL = 0x0000
WM_GETTEXT = 0x000D
WM_SPAWN_WORKER = 0x052C
SMTO_ABORTIFHUNG = 0x0002

RDW_REFRESH = 0x1 | 0x4 | 0x80 | 0x100  # INVALIDATE | ERASE | ALLCHILDREN | UPDATENOW (Deskland)

EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_REORDER = 0x8004
WINEVENT_OUTOFCONTEXT = 0x0000
OBJID_WINDOW = 0

SM_CXSCREEN = 0
SM_CYSCREEN = 1

# ---------------------------------------------------------------- prototypes
HWND = ctypes.c_void_p
LONG_PTR = ctypes.c_ssize_t

_get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
_set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
_get_long.argtypes = [HWND, ctypes.c_int]
_get_long.restype = LONG_PTR
_set_long.argtypes = [HWND, ctypes.c_int, LONG_PTR]
_set_long.restype = LONG_PTR

user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = HWND
user32.FindWindowExW.argtypes = [HWND, HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = HWND
user32.GetClassNameW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindow.argtypes = [HWND, wintypes.UINT]
user32.GetWindow.restype = HWND
user32.GetParent.argtypes = [HWND]
user32.GetParent.restype = HWND
user32.IsWindow.argtypes = [HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.SetParent.argtypes = [HWND, HWND]
user32.SetParent.restype = HWND
user32.SetWindowPos.argtypes = [HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.ScreenToClient.argtypes = [HWND, ctypes.POINTER(wintypes.POINT)]
user32.ScreenToClient.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.argtypes = [HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SendMessageTimeoutW.argtypes = [HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                       wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
user32.PostMessageW.argtypes = [HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.RedrawWindow.argtypes = [HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
user32.RedrawWindow.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowTextW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.PeekMessageW.restype = wintypes.BOOL

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL

WINEVENTPROC = ctypes.WINFUNCTYPE(None, HWND, wintypes.DWORD, HWND, wintypes.LONG, wintypes.LONG,
                                  wintypes.DWORD, wintypes.DWORD)
user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
user32.SetWinEventHook.restype = HWND
user32.UnhookWinEvent.argtypes = [HWND]
user32.UnhookWinEvent.restype = wintypes.BOOL


def _h(v: Any) -> int:
    """Normalise a handle (int / ctypes pointer / pythonnet IntPtr) to int."""
    if v is None:
        return 0
    if isinstance(v, int):
        return v
    if hasattr(v, "ToInt64"):
        return int(v.ToInt64())
    val = getattr(v, "value", v)
    return int(val or 0)


def class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def window_text(hwnd: int) -> str:
    """Title of hwnd.

    Cross-thread GetWindowText sends WM_GETTEXT and waits forever if that thread is not
    pumping (the cold-start deadlock). Same-thread reads go straight to the window proc.
    Everyone else gets SendMessageTimeout so a stuck thread cannot wedge setup.
    """
    hwnd = _h(hwnd)
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    pid = wintypes.DWORD()
    tid = int(user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or 0)
    if tid == int(kernel32.GetCurrentThreadId() or 0):
        user32.GetWindowTextW(hwnd, buf, 256)
        return buf.value
    got = ctypes.c_size_t()
    ok = user32.SendMessageTimeoutW(
        hwnd, WM_GETTEXT, 256, ctypes.addressof(buf), SMTO_ABORTIFHUNG, 200, ctypes.byref(got)
    )
    return buf.value if ok else ""


def window_responds(hwnd: int, timeout_ms: int = 50) -> bool:
    """True when hwnd's thread dispatches a sent WM_NULL within timeout_ms."""
    hwnd = _h(hwnd)
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    got = ctypes.c_size_t()
    return bool(user32.SendMessageTimeoutW(
        hwnd, WM_NULL, 0, 0, SMTO_ABORTIFHUNG, int(timeout_ms), ctypes.byref(got)
    ))


def pumping_top_level(title: str, timeout_ms: int = 50) -> int:
    """This process's top-level window titled `title`, once its UI thread is pumping."""
    hwnd = _find_own_top_level(title)
    if hwnd and window_responds(hwnd, timeout_ms):
        return hwnd
    return 0


def _style(hwnd: int) -> int:
    return _get_long(hwnd, GWL_STYLE) & 0xFFFFFFFF


def _exstyle(hwnd: int) -> int:
    return _get_long(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF


def _set_style(hwnd: int, value: int) -> None:
    _set_long(hwnd, GWL_STYLE, ctypes.c_int32(value & 0xFFFFFFFF).value)


def _set_exstyle(hwnd: int, value: int) -> None:
    _set_long(hwnd, GWL_EXSTYLE, ctypes.c_int32(value & 0xFFFFFFFF).value)


def make_process_dpi_aware() -> None:
    """Per-monitor-v2 if possible (Deskland does the same), else system DPI aware.

    Must run before pywebview creates its window. pywebview later calls
    SetProcessDPIAware(), which then simply fails and leaves this setting.
    """
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def primary_screen() -> tuple[int, int, int, int]:
    """Primary monitor rectangle in physical pixels (origin is always 0,0)."""
    return 0, 0, int(user32.GetSystemMetrics(SM_CXSCREEN)), int(user32.GetSystemMetrics(SM_CYSCREEN))


def dpi_scale() -> float:
    try:
        return float(user32.GetDpiForSystem()) / 96.0
    except Exception:
        return 1.0


# ---------------------------------------------------------------- finding the pywebview window
def find_window_hwnd(window: Any = None, title: str = "DiscPlay", timeout: float = 10.0) -> int:
    """HWND of the pywebview top-level window.

    pywebview 6.2 on Windows sets window.native to the WinForms BrowserForm, whose
    Handle is the top-level HWND. Fallback: top-level window of this process titled 'title'.
    """
    deadline = time.monotonic() + timeout
    while True:
        native = getattr(window, "native", None) if window is not None else None
        if native is not None:
            try:
                h = _h(native.Handle)
                if h and user32.IsWindow(h):
                    return h
            except Exception:
                pass
        h = _find_own_top_level(title)
        if h:
            return h
        if time.monotonic() > deadline:
            return 0
        time.sleep(0.1)


def _find_own_top_level(title: str) -> int:
    pid_self = kernel32.GetCurrentProcessId()
    found: list[int] = []

    def cb(h, _l):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value == pid_self and window_text(_h(h)) == title:
            found.append(_h(h))
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found[0] if found else 0


# ---------------------------------------------------------------- desktop layout discovery
def _request_workerw(progman: int, ready: Callable[[], bool]) -> None:
    """Ask Explorer to spawn the wallpaper layer. Send 0xD,1 only once (0xD,0 would delete it)."""
    res = ctypes.c_size_t()
    user32.SendMessageTimeoutW(progman, WM_SPAWN_WORKER, 0xD, 1, 0, 1000, ctypes.byref(res))
    for _ in range(20):
        if ready():
            return
        time.sleep(0.1)


def _find_classic_worker() -> int:
    host: list[int] = []

    def cb(h, _l):
        if user32.FindWindowExW(h, None, "SHELLDLL_DefView", None):
            host.append(_h(h))
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    if not host:
        return 0
    return _h(user32.FindWindowExW(None, host[0], "WorkerW", None))


def plan_attach() -> dict[str, Any]:
    """Decide (without changing anything) where Deskland's logic would put the window."""
    progman = _h(user32.FindWindowW("Progman", None))
    if not progman:
        return {"ok": False, "error": "Progman not found"}
    defview = _h(user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None))
    if defview:
        worker = _h(user32.FindWindowExW(progman, None, "WorkerW", None))
        return {
            "ok": True,
            "layout": "raised (Windows 11 24H2+)",
            "mode": "progman-layered-child",
            "parent": progman,
            "parent_class": "Progman",
            "insert_after": defview,
            "defview": defview,
            "wallpaper_workerw": worker,
        }
    worker = _find_classic_worker()
    return {
        "ok": worker != 0,
        "layout": "classic",
        "mode": "classic-workerw-child",
        "parent": worker,
        "parent_class": class_name(worker) if worker else "",
        "insert_after": 0,
        "defview": 0,
        "wallpaper_workerw": worker,
    }


def describe_desktop() -> dict[str, Any]:
    """Read-only description of the desktop window hierarchy and the attach target."""
    progman = _h(user32.FindWindowW("Progman", None))
    out: dict[str, Any] = {"progman": progman, "progman_children": [], "screen": primary_screen()}
    if not progman:
        return out
    child = 0
    while True:
        child = _h(user32.FindWindowExW(progman, child or None, None, None))
        if not child:
            break
        out["progman_children"].append((child, class_name(child), bool(user32.IsWindowVisible(child))))
    out.update(plan_attach())
    return out


# ---------------------------------------------------------------- docking state
class _Dock:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.hwnd = 0
        self.attached = False
        self.parent = 0
        self.z_anchor = 0
        self.raised = False
        self.mode = ""
        self.saved_style: int | None = None
        self.saved_exstyle: int | None = None
        self.last_parents: list[int] = []
        self.hook = 0
        self.hook_proc = None
        self.timer: threading.Thread | None = None
        self.timer_stop = threading.Event()
        self.z_fixes = 0
        self.z_paused = False  # true while the tray menu is open; z-order changes dismiss it
        self.on_destroyed: Callable[[], None] | None = None


_dock = _Dock()


def set_menu_tracking(active: bool) -> None:
    """Pause desktop z-order fixes while the tray menu is open.

    SetWindowPos on the docked window during TrackPopupMenu closes the menu at once.
    """
    _dock.z_paused = bool(active)


def _ensure_z_order() -> None:
    d = _dock
    if d.z_paused:
        return
    if not d.attached or not d.raised or not d.z_anchor or not user32.IsWindow(d.z_anchor):
        return
    if not user32.IsWindow(d.hwnd):
        return
    if _h(user32.GetWindow(d.z_anchor, GW_HWNDNEXT)) != d.hwnd:
        user32.SetWindowPos(d.hwnd, d.z_anchor, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        d.z_fixes += 1
    if d.mode == "progman-layered-child":
        w = 0
        while True:
            w = _h(user32.FindWindowExW(d.parent, w or None, "WorkerW", None))
            if not w:
                break
            if w != d.hwnd and user32.GetWindow(w, GW_HWNDNEXT):
                # not at the very bottom -> push the system wallpaper layer down
                user32.SetWindowPos(w, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def _fit_to_screen() -> None:
    d = _dock
    if not d.attached or not user32.IsWindow(d.hwnd) or not user32.IsWindow(d.parent):
        return
    x, y, w, h = primary_screen()
    pt = wintypes.POINT(x, y)
    user32.ScreenToClient(d.parent, ctypes.byref(pt))
    r = wintypes.RECT()
    pr = wintypes.RECT()
    user32.GetWindowRect(d.hwnd, ctypes.byref(r))
    user32.GetWindowRect(d.parent, ctypes.byref(pr))
    if (r.left - pr.left, r.top - pr.top, r.right - r.left, r.bottom - r.top) != (pt.x, pt.y, w, h):
        user32.SetWindowPos(d.hwnd, None, pt.x, pt.y, w, h, SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW)


def _start_watchers() -> None:
    d = _dock
    if d.raised and not d.hook:
        pid = wintypes.DWORD()
        progman = _h(user32.FindWindowW("Progman", None))
        user32.GetWindowThreadProcessId(progman, ctypes.byref(pid))

        def proc(_hook, _ev, _hwnd, id_object, _id_child, _thread, _time):
            try:
                if id_object == OBJID_WINDOW:
                    with d.lock:
                        _ensure_z_order()
            except Exception:
                pass

        d.hook_proc = WINEVENTPROC(proc)  # keep a reference so it is not garbage collected
        d.hook = _h(user32.SetWinEventHook(EVENT_OBJECT_CREATE, EVENT_OBJECT_REORDER, None,
                                          d.hook_proc, pid.value, 0, WINEVENT_OUTOFCONTEXT))

    if d.timer is None or not d.timer.is_alive():
        d.timer_stop.clear()

        def loop():
            # The WinEvent hook is installed on the WinForms UI thread, and Application.Run
            # delivers those callbacks. This thread only rechecks z-order. Pumping messages
            # here is wrong: DispatchMessage on a thread that does not own the window can
            # kill the process, and a z-order fix during TrackPopupMenu closes the tray menu.
            tick = 0
            while not d.timer_stop.is_set():
                tick += 1
                if tick % 4 == 0:  # every ~400 ms, like Deskland's icon timer
                    with d.lock:
                        if d.attached and not d.z_paused:
                            if not user32.IsWindow(d.hwnd):
                                # Explorer rebuilt the desktop and destroyed our child window
                                d.attached = False
                                cb = d.on_destroyed
                                if cb:
                                    threading.Thread(target=cb, daemon=True).start()
                            else:
                                _ensure_z_order()
                                _fit_to_screen()
                d.timer_stop.wait(0.1)

        d.timer = threading.Thread(target=loop, name="discplay-desktop-watch", daemon=True)
        d.timer.start()


def _stop_watchers() -> None:
    d = _dock
    d.timer_stop.set()
    if d.hook:
        user32.UnhookWinEvent(d.hook)
        d.hook = 0
        d.hook_proc = None


# ---------------------------------------------------------------- public API
def attach_to_desktop(hwnd: int, on_destroyed: Callable[[], None] | None = None) -> dict[str, Any]:
    """Dock hwnd behind the desktop icons, sized to the full primary monitor."""
    hwnd = _h(hwnd)
    d = _dock
    with d.lock:
        if not hwnd or not user32.IsWindow(hwnd):
            return {"ok": False, "error": "window handle not found"}
        if d.attached and d.hwnd == hwnd:
            return {"ok": True, "mode": d.mode, "already": True}

        progman = _h(user32.FindWindowW("Progman", None))
        if not progman:
            return {"ok": False, "error": "Progman not found"}
        defview = _h(user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None))
        raised = bool(defview)
        insert_after = 0
        z_anchor = 0

        if raised:
            if not user32.FindWindowExW(progman, None, "WorkerW", None):
                _request_workerw(progman, lambda: bool(user32.FindWindowExW(progman, None, "WorkerW", None)))
            parent = progman
            insert_after = defview
            z_anchor = defview
            mode = "progman-layered-child"
        else:
            worker = _find_classic_worker()
            if not worker:
                _request_workerw(progman, lambda: _find_classic_worker() != 0)
                worker = _find_classic_worker()
            if not worker:
                return {"ok": False, "error": "WorkerW / SHELLDLL_DefView not found"}
            parent = worker
            mode = "classic-workerw-child"

        if d.saved_style is None or d.hwnd != hwnd:
            d.saved_style = _style(hwnd)
            d.saved_exstyle = _exstyle(hwnd)

        # hide from taskbar + Alt+Tab, never activate; layered for the raised desktop
        ex = _exstyle(hwnd)
        ex = (ex | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
        if raised:
            ex |= WS_EX_LAYERED
        _set_exstyle(hwnd, ex)
        if raised:
            user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)

        style = _style(hwnd)
        style = (style & ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME)) | WS_CHILD | WS_VISIBLE
        _set_style(hwnd, style)
        user32.SetParent(hwnd, parent)

        x, y, w, h = primary_screen()
        pt = wintypes.POINT(x, y)
        user32.ScreenToClient(parent, ctypes.byref(pt))
        user32.SetWindowPos(hwnd, insert_after or None, pt.x, pt.y, w, h,
                            SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_FRAMECHANGED)

        d.hwnd = hwnd
        d.parent = parent
        d.z_anchor = z_anchor
        d.raised = raised
        d.mode = mode
        d.attached = True
        d.on_destroyed = on_destroyed
        if parent not in d.last_parents:
            d.last_parents.append(parent)
        _ensure_z_order()
        _start_watchers()

        actual_parent = _h(user32.GetParent(hwnd))
        return {
            "ok": actual_parent == parent,
            "mode": mode,
            "parent": parent,
            "parent_class": class_name(parent),
            "actual_parent": actual_parent,
            "screen": (w, h),
        }


def detach_from_desktop(hwnd: int, width: int = 1280, height: int = 720) -> dict[str, Any]:
    """Return to a normal frameless top-level window, centred, width x height logical px."""
    hwnd = _h(hwnd)
    d = _dock
    with d.lock:
        if not hwnd or not user32.IsWindow(hwnd):
            return {"ok": False, "error": "window handle not found"}
        parent = d.parent if d.attached else _h(user32.GetParent(hwnd))
        _stop_watchers()
        d.attached = False

        user32.SetParent(hwnd, None)
        if d.saved_style is not None:
            style = d.saved_style
        else:
            style = (_style(hwnd) & ~WS_CHILD) | WS_POPUP
        _set_style(hwnd, (style | WS_VISIBLE) & ~WS_CHILD)
        if d.saved_exstyle is not None:
            _set_exstyle(hwnd, d.saved_exstyle)
        else:
            _set_exstyle(hwnd, _exstyle(hwnd) & ~(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED))

        scale = dpi_scale()
        pw, ph = int(width * scale), int(height * scale)
        sx, sy, sw, sh = primary_screen()
        px, py = sx + max(sw - pw, 0) // 2, sy + max(sh - ph, 0) // 2
        user32.SetWindowPos(hwnd, None, px, py, pw, ph, SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW)
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)

        if parent and user32.IsWindow(parent):
            user32.RedrawWindow(parent, None, None, RDW_REFRESH)
        d.parent = 0
        return {"ok": True, "rect": (px, py, pw, ph)}


def cleanup_desktop() -> None:
    """Unparent and ask Explorer to repaint the desktop so no stale frame remains."""
    d = _dock
    with d.lock:
        _stop_watchers()
        if d.hwnd and user32.IsWindow(d.hwnd) and d.attached:
            user32.ShowWindow(d.hwnd, SW_HIDE)
            user32.SetParent(d.hwnd, None)
        d.attached = False
        parents = list(d.last_parents)
        progman = _h(user32.FindWindowW("Progman", None))
        if progman and progman not in parents:
            parents.append(progman)
        for p in parents:
            if p and user32.IsWindow(p):
                user32.RedrawWindow(p, None, None, RDW_REFRESH)
        d.parent = 0


def is_attached() -> bool:
    return _dock.attached and bool(user32.IsWindow(_dock.hwnd))


def describe_attachment(hwnd: int) -> dict[str, Any]:
    """Read-only: parent chain of hwnd and its sibling order under the parent."""
    hwnd = _h(hwnd)
    chain = []
    p = _h(user32.GetParent(hwnd))
    while p:
        chain.append((hex(p), class_name(p)))
        if class_name(p) == "Progman" or len(chain) > 5:
            break
        p = _h(user32.GetParent(p))
    siblings = []
    parent = _h(user32.GetParent(hwnd))
    if parent:
        c = 0
        while True:
            c = _h(user32.FindWindowExW(parent, c or None, None, None))
            if not c:
                break
            siblings.append((hex(c), class_name(c), window_text(c)))
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return {
        "hwnd": hex(hwnd),
        "class": class_name(hwnd),
        "parent_chain": chain,
        "siblings_top_to_bottom": siblings,
        "style": hex(_style(hwnd)),
        "exstyle": hex(_exstyle(hwnd)),
        "visible": bool(user32.IsWindowVisible(hwnd)),
        "rect": (r.left, r.top, r.right, r.bottom),
    }


def post_close(hwnd: int) -> None:
    user32.PostMessageW(_h(hwnd), WM_CLOSE, 0, 0)


# ---------------------------------------------------------------- visibility helpers
user32.GetLayeredWindowAttributes.argtypes = [HWND, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.BYTE),
                                             ctypes.POINTER(wintypes.DWORD)]
user32.GetLayeredWindowAttributes.restype = wintypes.BOOL
SW_SHOWNA = 8


def show_window(hwnd: int) -> None:
    hwnd = _h(hwnd)
    if hwnd and user32.IsWindow(hwnd):
        user32.ShowWindow(hwnd, SW_SHOWNA)


def reapply_dock_visuals(hwnd: int) -> None:
    """Make sure a docked window is visible, fully opaque (layered alpha 255) and full screen."""
    hwnd = _h(hwnd)
    d = _dock
    with d.lock:
        if not hwnd or not user32.IsWindow(hwnd):
            return
        if d.raised:
            ex = _exstyle(hwnd)
            if not ex & WS_EX_LAYERED:
                _set_exstyle(hwnd, ex | WS_EX_LAYERED)
            user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
        if not _style(hwnd) & WS_VISIBLE:
            _set_style(hwnd, _style(hwnd) | WS_VISIBLE)
        user32.ShowWindow(hwnd, SW_SHOWNA)
        _fit_to_screen()
        _ensure_z_order()
        user32.RedrawWindow(hwnd, None, None, RDW_REFRESH)


def describe_visibility(hwnd: int) -> dict[str, Any]:
    """Read-only visibility report in physical pixels (makes this thread per-monitor DPI aware)."""
    hwnd = _h(hwnd)
    try:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    if not hwnd or not user32.IsWindow(hwnd):
        return {"exists": False}
    key = wintypes.DWORD()
    alpha = wintypes.BYTE()
    flags = wintypes.DWORD()
    layered_ok = bool(user32.GetLayeredWindowAttributes(hwnd, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags)))
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    parent = _h(user32.GetParent(hwnd))
    siblings = []
    if parent:
        c = 0
        while True:
            c = _h(user32.FindWindowExW(parent, c or None, None, None))
            if not c:
                break
            siblings.append(d_name(c))
    hidden_children = []
    stack = [hwnd]
    while stack:
        p = stack.pop()
        c = 0
        while True:
            c = _h(user32.FindWindowExW(p, c or None, None, None))
            if not c:
                break
            stack.append(c)
            if not user32.IsWindowVisible(c):
                hidden_children.append((hex(c), class_name(c)))
    _, _, sw, sh = primary_screen()
    return {
        "exists": True,
        "visible": bool(user32.IsWindowVisible(hwnd)),
        "style": hex(_style(hwnd)),
        "exstyle": hex(_exstyle(hwnd)),
        "layered_alpha": alpha.value if layered_ok else None,
        "rect": (r.left, r.top, r.right, r.bottom),
        "screen": (sw, sh),
        "parent": class_name(parent) if parent else None,
        "siblings_top_to_bottom": siblings,
        "hidden_children": hidden_children,
    }


def d_name(h: int) -> str:
    t = window_text(h)
    return class_name(h) + (f" '{t}'" if t else "")

