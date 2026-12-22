"""DiscPlay - Windows now-playing display.

Default launch docks the window behind the desktop icons (Deskland-style desktop
background) and starts listening. Controls then live in the system tray icon,
because clicks on the desktop go to the desktop icons, not to DiscPlay.

    pythonw main.py            desktop background mode (default), starts listening
    pythonw main.py --window   normal frameless 1280x720 window
    ... --debug                open WebView2 dev tools
"""
from __future__ import annotations

import ctypes
import json
import os
import re
from collections import deque
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

import desktop_host

desktop_host.make_process_dpi_aware()  # before pywebview creates the window

import webview  # noqa: E402

from audio import AudioEngine  # noqa: E402
from recognizer import AUDIOTAG_TAKE_S, identify  # noqa: E402
import manual_album_dialog  # noqa: E402
import theme_settings_dialog  # noqa: E402
import local_media  # noqa: E402

def _app_dir() -> Path:
    """Folder that holds ui/, cache/ and the optional .dev.var.

    Source run: the folder of this .py file. Frozen PyInstaller .exe: the folder of
    DiscPlay.exe, so ui/ (theme packs included) and cache/ live beside the .exe.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE_DIR = _app_dir()
UI_FILE = BASE_DIR / "ui" / "index.html"
LOG_FILE = BASE_DIR / "cache" / "discplay.log"
HISTORY_FILE = BASE_DIR / "cache" / "history.json"  # last RECENT_MAX matched tracks (tray Recent Tracks)
PLAY_LOG_FILE = BASE_DIR / "cache" / "play_history.log"  # human-readable log of every detected track
RECENT_MAX = 10

QUIET_RMS = 0.004  # absolute floor: below this nothing is ever treated as music
NEW_TRACK_HOLD_S = 6.0  # music needed before the one auto-identify of a new track
TRACK_GAP_S = 0.9  # continuous relative drop that counts as the gap between two tracks
AUTO_POLL_S = 0.25  # state-machine tick
LEVEL_WINDOW_S = 0.4  # audio window used for the level measurement
PLAY_EMA_ALPHA = 0.06  # slow smoothing of the playing level
DROP_RATIO = 0.28  # gap = level below 28% of the playing level ...
DROP_CAP = 0.035  # ... but never require a drop below this
FLOOR_EMA_ALPHA = 0.05  # slow smoothing of the quiet-room baseline
START_RATIO = 2.0  # new music = level >= 2x the quiet baseline ...
START_CAP = 0.025  # ... but never require more than this
DIP_TOLERANCE_S = 0.5  # brief dips allowed while waiting for a new track to settle
AFTER_END_S = 10.0  # end-of-track check runs this long after the estimated end
SAME_TRACK_RETRY_S = 25.0  # follow-up delay when the end-of-track check hears the same song
MAX_SAME_TRACK_RETRIES = 3
MIN_REMAINING_S = 5.0
MAX_REMAINING_S = 900.0
BOUNDARY_SUPPRESS_S = 20.0  # ignore the duration timer this long after a gap-triggered identify
FLOOR_WINDOW_S = 45.0  # room floor = quietest level seen in this sliding window
IDENTIFY_WATCHDOG_S = 30.0  # an identify that has not finished by then is abandoned
ERROR_RETRY_S = 12.0  # after a failed (not "no match") identify, try again once music continues
MAX_ERROR_RETRIES = 2
NO_MATCH_RETRY_DELAYS = (15.0, 25.0, 35.0)  # bounded retries after a no match while the track keeps playing

# Default window is 16:9 so the Broadway theme plate (1280x720) opens pixel-perfect.
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 720

EXIT_EVENT_NAME = "Local\\DiscPlay_Exit_9f3c"
_THEME_ID = re.compile(r"[A-Za-z0-9_-]+")
_theme_skip_logged: set[str] = set()


def _skip_theme(name: str, reason: str) -> None:
    if name in _theme_skip_logged:
        return
    _theme_skip_logged.add(name)
    log(f"theme skipped: {name} ({reason})")


def installed_themes() -> list[dict[str, str]]:
    """Packs under ui/themes/<id>/ that have theme.json, theme.css, and theme.js.

    The folder name is the theme id. Anything else is not offered, and its script
    is never read, so a pack that is not installed has nothing for the player to run.
    """
    root = BASE_DIR / "ui" / "themes"
    found: list[dict[str, str]] = []
    if not root.is_dir():
        return found
    for folder in sorted(root.iterdir(), key=_theme_sort_key):
        if not folder.is_dir() or not _THEME_ID.fullmatch(folder.name):
            continue
        meta_path = folder / "theme.json"
        if not meta_path.is_file():
            continue
        if not (folder / "theme.css").is_file() or not (folder / "theme.js").is_file():
            _skip_theme(folder.name, "missing theme.css or theme.js")
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            _skip_theme(folder.name, "theme.json unreadable")
            continue
        if not isinstance(meta, dict) or str(meta.get("id") or "") != folder.name:
            _skip_theme(folder.name, "id does not match its folder")
            continue
        found.append(
            {
                "id": folder.name,
                "label": str(meta.get("label") or folder.name),
                "chrome": "autohide" if meta.get("chrome") == "autohide" else "bar",
                "controls": "stage" if meta.get("controls") == "stage" else "chrome",
            }
        )
    return found


# Theme order in the picker and the tray, and the default theme first.
THEME_ORDER = ("bento", "broadway", "flipclock", "soundburger", "slideshow")


def _theme_sort_key(folder: Path) -> tuple[int, str]:
    name = folder.name.lower()
    rank = THEME_ORDER.index(name) if name in THEME_ORDER else len(THEME_ORDER)
    return (rank, name)


def default_theme_id(themes: list[dict[str, str]] | None = None) -> str | None:
    """MiniDisc Bento when it is installed, otherwise the first listed theme.

    A saved theme that is no longer installed (for example the removed Hi-Fi
    pack) is not in the list, so the UI falls back to this default.
    """
    themes = installed_themes() if themes is None else themes
    for theme in themes:
        if theme["id"] == THEME_ORDER[0]:
            return theme["id"]
    return themes[0]["id"] if themes else None


def theme_script(theme_id: str) -> str | None:
    """Return one installed pack's script. Unknown ids and paths outside ui/themes are refused."""
    theme_id = str(theme_id or "")
    if not _THEME_ID.fullmatch(theme_id):
        return None
    if not any(theme["id"] == theme_id for theme in installed_themes()):
        return None
    root = (BASE_DIR / "ui" / "themes").resolve()
    path = (root / theme_id / "theme.js").resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    try:
        return path.read_text(encoding="utf-8")
    except Exception:
        return None


def log(msg: str) -> None:
    try:
        LOG_FILE.parent.mkdir(exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 512_000:
            LOG_FILE.unlink()
        with open(LOG_FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def _norm_text(v: Any) -> str:
    return re.sub(r"[^\w]+", "", str(v or "").lower())


def _same_track(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    if not a or not b:
        return False
    if a.get("key") and b.get("key") and str(a["key"]) == str(b["key"]):
        return True
    return _norm_text(a.get("title")) == _norm_text(b.get("title")) and _norm_text(a.get("artist")) == _norm_text(
        b.get("artist")
    )


def _track_label(t: dict[str, Any] | None) -> str:
    if not t:
        return "<none>"
    return f"{t.get('artist', '')} - {t.get('title', '')}"


# ---------------------------------------------------------------- recent tracks / clipboard
def track_copy_text(t: dict[str, Any] | None) -> str:
    """'Artist - Title', or just the part that is known."""
    if not t:
        return ""
    artist = str(t.get("artist") or "").strip()
    title = str(t.get("title") or "").strip()
    if artist and title:
        return f"{artist} - {title}"
    return artist or title


def _history_entry(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": str(t.get("key") or ""),
        "artist": str(t.get("artist") or ""),
        "title": str(t.get("title") or ""),
        "album": str(t.get("album") or ""),
        "year": str(t.get("year") or ""),
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def load_recent_history(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or HISTORY_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except Exception:
        log("recent history unreadable: " + traceback.format_exc(limit=1).strip().splitlines()[-1])
        return []
    if isinstance(data, dict):
        data = data.get("tracks")
    if not isinstance(data, list):
        return []
    out = [e for e in data if isinstance(e, dict) and (e.get("artist") or e.get("title"))]
    return out[:RECENT_MAX]


def add_recent_track(
    history: list[dict[str, Any]], track: dict[str, Any], limit: int = RECENT_MAX
) -> list[dict[str, Any]]:
    """Newest first; a re-detected track moves to the top instead of being duplicated."""
    entry = _history_entry(track)
    kept = [
        e
        for e in history
        if not _same_track(e, entry)
        and track_copy_text(e).lower() != track_copy_text(entry).lower()
    ]
    return ([entry] + kept)[:limit]


def save_recent_history(history: list[dict[str, Any]], path: Path | None = None) -> bool:
    """Atomic UTF-8 write (temp file + replace) so a crash never leaves half a file."""
    path = path or HISTORY_FILE
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"tracks": history[:RECENT_MAX]}, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
        return True
    except Exception:
        log("recent history save failed: " + traceback.format_exc())
        try:
            tmp.unlink()
        except Exception:
            pass
        return False


def play_log_line(track: dict[str, Any], when: str | None = None) -> str:
    stamp = when or time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp}  {track_copy_text(track)}"
    album = str(track.get("album") or "").strip()
    year = str(track.get("year") or "").strip()
    extra = ", ".join(x for x in (album, year) if x)
    if extra:
        line += f"  ({extra})"
    return line


def append_play_log(track: dict[str, Any], path: Path | None = None) -> None:
    path = path or PLAY_LOG_FILE
    try:
        path.parent.mkdir(exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(play_log_line(track) + "\n")
    except Exception:
        log("play history log failed: " + traceback.format_exc())


def _copy_to_clipboard(text: str) -> bool:
    """Put Unicode text on the Windows clipboard (CF_UNICODETEXT), safe from any thread."""
    if sys.platform != "win32":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = ctypes.c_int
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    data = str(text).encode("utf-16-le") + b"\x00\x00"
    opened = False
    for _ in range(20):  # another app may hold the clipboard for a moment
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.025)
    if not opened:
        log("clipboard: OpenClipboard failed")
        return False
    handle = None
    ok = False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        handle = None  # the clipboard owns the memory now
        ok = True
    except Exception:
        log("clipboard copy failed: " + traceback.format_exc())
        return False
    finally:
        user32.CloseClipboard()
    return ok



APP_STATE_PATH = BASE_DIR / "cache" / "app_state.json"


def load_app_state() -> dict[str, Any]:
    try:
        if APP_STATE_PATH.is_file():
            data = json.loads(APP_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        log("load_app_state failed: " + traceback.format_exc())
    return {}


def save_app_state(state: dict[str, Any]) -> None:
    try:
        APP_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = APP_STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, APP_STATE_PATH)
    except Exception:
        log("save_app_state failed: " + traceback.format_exc())


class Api:
    def __init__(self, mode: str) -> None:
        self._window: webview.Window | None = None
        self.audio = AudioEngine()
        self._lock = threading.Lock()
        self._track: dict[str, Any] | None = None
        self._status = "Idle"
        self._identifying = False
        saved_state = load_app_state()
        self._auto = bool(saved_state.get("auto_identify", True))
        self._saved_device_id: int | None = saved_state.get("device_id") if isinstance(saved_state.get("device_id"), int) else None
        self._no_match = False
        # Track-boundary auto-identify state machine: SILENT -> ACTIVE_WAITING -> PLAYING
        self._auto_state = "SILENT"
        self._active_since: float | None = None
        self._quiet_since: float | None = None
        self._dip_since: float | None = None
        self._playing_rms: float | None = None
        self._floor_rms: float | None = None
        self._floor_hist: deque[tuple[float, float]] = deque()  # (time, level) over FLOOR_WINDOW_S
        # Trigger B: end-of-track timer from Shazam offset + track duration
        self._next_check_at: float | None = None
        self._same_retries = 0
        self._boundary_suppress_until = 0.0
        self._auto_log_at = 0.0
        self._identify_started_at = 0.0
        self._identify_token = 0  # bumped per identify; results from abandoned identifies are ignored
        self._error_retries = 0
        self._error_retry_at: float | None = None
        self._error_retry_kind = "new_track"
        self._no_match_retries = 0
        self._identify_seconds = 10.0  # clip length for the identify currently running
        self._stop_evt = threading.Event()
        self._auto_thread = threading.Thread(target=self._auto_loop, daemon=True)
        self._auto_thread.start()
        # desktop / window mode + theme shared with the tray and the UI
        self.mode = mode  # "desktop" or "window"
        self.mode_rev = 0
        _saved_theme = saved_state.get("theme")
        self.theme: str | None = (
            _saved_theme
            if isinstance(_saved_theme, str) and any(t["id"] == _saved_theme for t in installed_themes())
            else None
        )
        self.theme_rev = 0  # bumped when the tray changes the theme
        self.hwnd = 0
        self.tray: "Tray | None" = None
        self.app: "App | None" = None
        # Recent Tracks (tray submenu) and the play history log
        self._history_lock = threading.Lock()
        self._recent: list[dict[str, Any]] = load_recent_history()
        self._last_logged: dict[str, Any] | None = None
        # Manual album (tray "Set Album (Manual)..."): locks the shown album and pauses Auto-Identify
        self._manual: dict[str, Any] | None = None
        # Theme Settings (declarative per-theme config; tray "Theme Settings…")
        self.theme_config_rev = 0  # bumped when theme settings are saved
        self._media: local_media.MediaServer | None = None
        self._media_lock = threading.Lock()

    def bind(self, window: webview.Window) -> None:
        self._window = window

    def _persist_app_state(self) -> None:
        dev = self.audio.device_id if self.audio.device_id is not None else self._saved_device_id
        save_app_state({
            "theme": self.theme,
            "device_id": dev,
            "auto_identify": bool(self._auto),
        })

    # ---------- devices / listening ----------
    def get_devices(self) -> dict[str, Any]:
        try:
            return {"ok": True, "devices": self.audio.list_devices()}
        except Exception as exc:
            return {"ok": False, "devices": [], "error": str(exc)}

    def start_listening(self, device_id: int | None = None) -> dict[str, Any]:
        res = self.audio.start(device_id)
        with self._lock:
            self._status = "Listening" if res.get("ok") else f"Audio error: {res.get('error')}"
            if res.get("ok"):
                # restart the state machine so a track already playing gets one identify after 8 s
                self._reset_auto_state()
                if self.audio.device_id is not None:
                    self._saved_device_id = self.audio.device_id
        if res.get("ok") and device_id is not None:
            self._persist_app_state()
        return res

    def _reset_auto_state(self) -> None:
        self._auto_state = "SILENT"
        self._active_since = None
        self._quiet_since = None
        self._dip_since = None
        self._playing_rms = None
        self._next_check_at = None
        self._same_retries = 0
        self._no_match = False
        self._no_match_retries = 0

    def stop_listening(self) -> dict[str, Any]:
        res = self.audio.stop()
        with self._lock:
            self._status = "Stopped"
        return res

    def set_auto_identify(self, enabled: bool) -> dict[str, Any]:
        if enabled and self.manual_album_active():
            # turning Auto-Identify back on releases the manual album lock
            self.clear_manual_album(resume_auto=False)
        self._auto = bool(enabled)
        self._persist_app_state()
        return {"ok": True, "auto": self._auto}

    # ---------- manual album (tray) ----------
    def manual_album_active(self) -> bool:
        with self._lock:
            return self._manual is not None

    def _manual_track_locked(self) -> dict[str, Any]:
        """Build the display dict for the manual album (album-only, no track title). Caller holds _lock."""
        m = self._manual or {}
        album = str(m.get("album") or "")
        return {
            "ok": True,
            "matched": True,
            "title": album,
            "artist": str(m.get("artist") or ""),
            "album": "",
            "year": str(m.get("year") or ""),
            "genre": str(m.get("genre") or ""),
            "artwork_url": str(m.get("artwork_url") or ""),
            "artwork": m.get("artwork") or "",
            "key": "",
            "match_source": "manual",
            "manual": True,
            "offset_s": None,
            "duration_s": None,
        }

    def set_manual_album(self, details: dict[str, Any]) -> dict[str, Any]:
        """Lock a looked-up album on screen: pause Auto-Identify, keep listening/visuals running."""
        with self._lock:
            self._manual = dict(details)
            self._auto = False
            self._identify_token += 1  # a Shazam result still on its way is ignored
            self._identifying = False
            self._track = self._manual_track_locked()
            self._no_match = False
            self._status = "Manual"
            self._next_check_at = None
            self._error_retry_at = None
            track = dict(self._track)
        self._record_detected(track)
        log(f"manual album set: {_track_label(track)} source={details.get('source')}")
        return {"ok": True}

    def clear_manual_album(self, resume_auto: bool = True) -> dict[str, Any]:
        with self._lock:
            if self._manual is None:
                return {"ok": True, "cleared": False}
            self._manual = None
            if self._track and self._track.get("manual"):
                self._track = None
            if resume_auto:
                self._auto = True
            self._reset_auto_state()
            self._status = "Listening" if self.audio.listening else "Idle"
        log(f"manual album cleared; auto-identify={'on' if self._auto else 'off'}")
        return {"ok": True, "cleared": True}

    def open_manual_album_dialog(self) -> None:
        manual_album_dialog.open_dialog(self, log)

    # ---------- theme settings + local photos (generic for any theme pack) ----------
    def active_theme_id(self) -> str | None:
        themes = installed_themes()
        if self.theme and any(t["id"] == self.theme for t in themes):
            return self.theme
        return default_theme_id(themes)

    def get_theme_config(self, theme_id: str | None = None) -> dict[str, Any]:
        tid = str(theme_id or self.active_theme_id() or "")
        if not any(t["id"] == tid for t in installed_themes()):
            return {"ok": False, "config": {}, "schema": []}
        label, schema = theme_settings_dialog.load_schema(BASE_DIR, tid)
        return {
            "ok": True, "theme": tid, "label": label, "schema": schema,
            "config": theme_settings_dialog.get_config(BASE_DIR, tid), "rev": self.theme_config_rev,
        }

    def on_theme_config_saved(self, theme_id: str, cfg: dict[str, Any]) -> None:
        self.theme_config_rev += 1  # the UI re-reads the config on its next get_state poll
        safe = {k: v for k, v in cfg.items()}
        log(f"theme settings saved: {theme_id} {safe}")

    def open_theme_settings_dialog(self) -> None:
        tid = self.active_theme_id()
        if tid and theme_settings_dialog.has_settings(BASE_DIR, tid):
            theme_settings_dialog.open_dialog(BASE_DIR, tid, self.on_theme_config_saved, log)

    def _media_server(self) -> local_media.MediaServer:
        with self._media_lock:
            if self._media is None:
                self._media = local_media.MediaServer(log)
                self._media.start()
            return self._media

    def list_theme_images(self, folder: str = "", recursive: bool = True, orientation: str = "both") -> dict[str, Any]:
        """Readable photos in a local folder, served through the locked-down localhost image server.

        Videos, sidecars, hidden and unreadable files are ignored. Never raises to the UI.
        """
        try:
            if isinstance(recursive, str):
                recursive = recursive.strip().lower() not in {"false", "0", "no", ""}
            scan = local_media.scan_images(str(folder or ""), bool(recursive))
            if not scan["ok"]:
                return {"ok": False, "items": [], "total_images": 0, "ignored_count": 0, "reason": scan["error"]}
            images = scan["images"]
            chosen = local_media.filter_orientation(images, str(orientation or "both"))
            srv = self._media_server()
            ids = srv.register([i["path"] for i in chosen])
            items = [
                {"url": srv.url(iid), "width": i["width"], "height": i["height"],
                 "orientation": i["orientation"], "name": i["name"]}
                for iid, i in zip(ids, chosen)
            ]
            ignored = sum(scan["ignored"].values())
            log(f"theme images: {folder!r} recursive={bool(recursive)} orientation={orientation} "
                f"photos={len(images)} shown={len(items)} ignored={ignored} {scan['ignored']}")
            return {"ok": True, "items": items, "total_images": len(images), "ignored_count": ignored,
                    "ignored": scan["ignored"]}
        except Exception:
            log("list_theme_images failed: " + traceback.format_exc())
            return {"ok": False, "items": [], "total_images": 0, "ignored_count": 0}

    # ---------- identification ----------
    def identify_now(self, kind: str = "manual") -> dict[str, Any]:
        if self.manual_album_active():
            return {"ok": False, "error": "Manual album is set. Clear it to identify by audio."}
        if not self.audio.listening:
            return {"ok": False, "error": "Not listening. Press Listen first."}
        with self._lock:
            if self._identifying:
                return {"ok": False, "error": "Already identifying."}
            self._identifying = True
            self._identify_started_at = time.monotonic()
            self._identify_token += 1
            token = self._identify_token
            self._status = "Identifying..."
        log(f"identify start kind={kind} state={self._auto_state}")
        threading.Thread(
            target=self._identify_worker, args=(kind, token, self._clip_seconds_for(kind)), daemon=True
        ).start()

    def _clip_seconds_for(self, kind: str) -> float:
        """Clip length sent to Shazam. The first shot of a new track happens ~6 s after the music
        started, so a 10 s clip would include ~4 s of pre-track silence/gap; trim it to the audio
        since the track started (at least 6 s). Retries and manual identifies use the full 10 s."""
        if kind != "new_track":
            return 10.0
        with self._lock:
            active_since = self._active_since
        if active_since is None:
            return 10.0
        active_elapsed = time.monotonic() - active_since
        return round(min(10.0, max(6.0, active_elapsed)), 2)
        return {"ok": True, "started": True}

    def _audiotag_window(self) -> float:
        """Seconds of the current song AudioTag may hear. Limited to audio since this
        track started, so a miss at the top of a song is not matched as the previous one."""
        with self._lock:
            active_since = self._active_since
        if active_since is None:
            return AUDIOTAG_TAKE_S
        return min(AUDIOTAG_TAKE_S, max(0.0, time.monotonic() - active_since))

    def _seconds_until_audiotag(self) -> float:
        """How long until this song has the 15 s AudioTag needs. Zero once it does.

        Caller holds ``_lock``. The lock is not re-entrant.
        """
        active_since = self._active_since
        if active_since is None:
            return AUDIOTAG_TAKE_S
        return max(0.0, AUDIOTAG_TAKE_S - (time.monotonic() - active_since))

    def _identify_worker(self, kind: str = "manual", token: int | None = None, seconds: float = 10.0) -> None:
        started = time.monotonic()
        try:
            window = max(seconds, self._audiotag_window())
            pcm, rate = self.audio.latest(window)
            if seconds < 10.0:
                log(f"identify clip kind={kind} trimmed to {seconds:.1f}s (audio since track start)")
            result = identify(pcm, rate, seconds=seconds)
        except Exception as exc:
            result = {"ok": False, "matched": False, "error": f"Identify error: {exc}"}
        finished = time.monotonic()
        with self._lock:
            stale = token is not None and token != self._identify_token
        if stale:
            log(f"identify result kind={kind} ignored (abandoned after watchdog), took {finished - started:.1f}s")
            return
        try:
            self._apply_identify_result(result, kind, started, finished)
        except Exception:
            log("apply identify result failed: " + traceback.format_exc())
        finally:
            with self._lock:
                if token is None or token == self._identify_token:
                    self._identifying = False
        log(f"identify finished kind={kind} in {finished - started:.1f}s")

    def _schedule_end_check(self, result: dict[str, Any], started: float, finished: float) -> str:
        """Trigger B: plan one re-check about 10 s after this track is estimated to end."""
        self._next_check_at = None
        duration = result.get("duration_s")
        offset = result.get("offset_s")
        if duration is None:
            return "no duration; relying on gap detection"
        try:
            duration = float(duration)
            offset_f = float(offset) if offset is not None else 0.0
        except (TypeError, ValueError):
            return "bad duration/offset; relying on gap detection"
        # matches[0].offset is the song position of the START of the recognised clip, and the
        # clip ended at about `started`, so the song position now is about offset + clip length.
        clip_len = float(result.get("clip_len_s") or 10.0)
        position_end = offset_f + clip_len if offset is not None else 0.0
        remaining = duration - position_end
        if offset is not None and remaining < MIN_REMAINING_S <= duration - offset_f:
            # clip shorter than we sent: treat offset as the position (later check, never earlier)
            remaining = duration - offset_f
        if not (MIN_REMAINING_S <= remaining <= MAX_REMAINING_S):
            return f"remaining {remaining:.1f}s outside range; relying on gap detection"
        delay = remaining + AFTER_END_S - (finished - started)
        delay = max(delay, AFTER_END_S)
        self._next_check_at = finished + delay
        return f"remaining={remaining:.1f}s next_check_in={delay:.1f}s"

    def _record_detected(self, result: dict[str, Any]) -> None:
        """Remember a matched track: Recent Tracks cache (last 10) + play_history.log.

        Consecutive detections of the same song (end checks, retries) are logged once.
        """
        try:
            with self._history_lock:
                self._recent = add_recent_track(self._recent, result)
                save_recent_history(self._recent)
                last = self._last_logged
                repeat = last is not None and (
                    _same_track(last, result)
                    or track_copy_text(last).lower() == track_copy_text(result).lower()
                )
                if not repeat and track_copy_text(result):
                    append_play_log(result)
                    self._last_logged = _history_entry(result)
        except Exception:
            log("record detected track failed: " + traceback.format_exc())

    def recent_tracks(self) -> list[dict[str, Any]]:
        with self._history_lock:
            return [dict(e) for e in self._recent[:RECENT_MAX]]

    def copy_text(self, text: str) -> dict[str, Any]:
        """Called by the UI (Window mode) to copy text to the Windows clipboard."""
        ok = _copy_to_clipboard(str(text or ""))
        return {"ok": ok}

    def _apply_identify_result(self, result: dict[str, Any], kind: str, started: float, finished: float) -> None:
        with self._lock:
            if self._manual is not None:
                log(f"identify result kind={kind} ignored (manual album is set)")
                return
            prev = self._track
            if result.get("matched"):
                self._record_detected(result)
                same = _same_track(prev, result)
                self._track = result
                self._no_match = False
                self._status = "Matched"
                self._error_retries = 0
                self._error_retry_at = None
                self._no_match_retries = 0
                if kind == "end_check" and same:
                    self._same_retries += 1
                    if self._same_retries <= MAX_SAME_TRACK_RETRIES:
                        self._next_check_at = finished + SAME_TRACK_RETRY_S
                        sched = (
                            f"same track; retry {self._same_retries}/{MAX_SAME_TRACK_RETRIES} "
                            f"in {SAME_TRACK_RETRY_S:.0f}s"
                        )
                    else:
                        self._next_check_at = None
                        sched = "same track; retries exhausted, waiting for gap/manual"
                    log(f"identify result kind={kind} {_track_label(result)} {sched}")
                else:
                    self._same_retries = 0
                    sched = self._schedule_end_check(result, started, finished)
                    if prev and not same:
                        log(f"track changed: {_track_label(prev)} -> {_track_label(result)}")
                    log(
                        f"identify result kind={kind} matched {_track_label(result)} "
                        f"via={result.get('match_source') or 'shazam'} "
                        f"names={result.get('name_source')} "
                        f"offset_s={result.get('offset_s')} duration_s={result.get('duration_s')} "
                        f"({result.get('duration_source')}) clip_len_s={result.get('clip_len_s')} {sched}"
                    )
                if self._auto_state != "PLAYING":
                    log(f"auto state {self._auto_state} -> PLAYING (identified)")
                    self._auto_state = "PLAYING"
                    self._playing_rms = None
                    self._quiet_since = None
            elif result.get("ok"):
                # No match: clear the old track and show the fallback art. If the music keeps
                # playing (e.g. the first shot landed in a quiet intro), retry a bounded number
                # of times; otherwise wait for the next track gap or a manual Identify Now.
                self._track = None
                self._no_match = True
                self._status = "No match"
                self._same_retries = 0
                # A 6 s first shot is too short for AudioTag. Wait until 15 s of this song
                # is in the buffer, and do not spend a retry on that wait.
                if str(result.get("audiotag") or "").startswith("under ") and self._auto_state == "PLAYING":
                    delay = max(1.0, self._seconds_until_audiotag())
                    self._next_check_at = finished + delay
                    log(
                        f"identify result kind={kind} no match; fallback art; "
                        f"audiotag=wait {delay:.0f}s until {AUDIOTAG_TAKE_S:.0f}s is recorded"
                    )
                elif self._auto_state == "PLAYING" and self._no_match_retries < len(NO_MATCH_RETRY_DELAYS):
                    delay = NO_MATCH_RETRY_DELAYS[self._no_match_retries]
                    self._no_match_retries += 1
                    self._next_check_at = finished + delay
                    log(
                        f"identify result kind={kind} no match; fallback art; "
                        f"audiotag={result.get('audiotag') or '-'}; "
                        f"retry {self._no_match_retries}/{len(NO_MATCH_RETRY_DELAYS)} in {delay:.0f}s"
                    )
                else:
                    self._next_check_at = None
                    log(
                        f"identify result kind={kind} no match; audiotag={result.get('audiotag') or '-'}; "
                        "retries exhausted, waiting for next track gap"
                    )
            else:
                self._status = result.get("error") or "Identify failed"
                if str(result.get("audiotag") or "").startswith("under ") and self._auto_state == "PLAYING":
                    delay = max(1.0, self._seconds_until_audiotag())
                    self._next_check_at = finished + delay
                    log(
                        f"identify result kind={kind} error: {result.get('error')} "
                        f"audiotag=wait {delay:.0f}s until {AUDIOTAG_TAKE_S:.0f}s is recorded"
                    )
                    return
                # A failed request (timeout, rate limit, network) is not "no match": retry a
                # limited number of times while music keeps playing, otherwise the track
                # would stay unidentified until the next gap.
                if kind == "end_check" and self._same_retries < MAX_SAME_TRACK_RETRIES:
                    self._same_retries += 1
                    self._next_check_at = finished + SAME_TRACK_RETRY_S
                    retry = f"end-check retry {self._same_retries}/{MAX_SAME_TRACK_RETRIES} in {SAME_TRACK_RETRY_S:.0f}s"
                elif self._error_retries < MAX_ERROR_RETRIES:
                    self._error_retries += 1
                    self._error_retry_at = finished + ERROR_RETRY_S
                    self._error_retry_kind = kind if kind != "manual" else "new_track"
                    retry = f"retry {self._error_retries}/{MAX_ERROR_RETRIES} in {ERROR_RETRY_S:.0f}s"
                else:
                    retry = "retries exhausted"
                log(
                    f"identify result kind={kind} error: {result.get('error')} "
                    f"audiotag={result.get('audiotag') or '-'} ({retry})"
                )

    def _update_floor(self, now: float, level: float) -> None:
        """Room/noise floor = quietest level in the last FLOOR_WINDOW_S seconds, so it follows
        the gaps between tracks and forgets old digital silence (e.g. before audio starts)."""
        h = self._floor_hist
        h.append((now, level))
        while h and now - h[0][0] > FLOOR_WINDOW_S:
            h.popleft()
        self._floor_rms = min(lv for _, lv in h)

    def _start_threshold(self) -> float:
        floor = self._floor_rms if self._floor_rms is not None else QUIET_RMS
        return min(max(QUIET_RMS * 1.25, floor * START_RATIO), START_CAP)

    def _drop_threshold(self) -> float:
        playing = self._playing_rms if self._playing_rms is not None else QUIET_RMS
        return max(QUIET_RMS, min(playing * DROP_RATIO, DROP_CAP))

    def _auto_step(self, now: float, level: float) -> str | None:
        """Advance the auto-identify state machine by one tick.

        Returns the identify kind to fire ("new_track" or "end_check") or None.
        Only touches state + log, so a simulation can drive it with fake time and levels.
        """
        fire: str | None = None
        msgs: list[str] = []
        with self._lock:
            self._update_floor(now, level)
            state = self._auto_state
            if state == "SILENT":
                start_thr = self._start_threshold()
                if level >= start_thr:
                    self._auto_state = "ACTIVE_WAITING"
                    self._active_since = now
                    self._dip_since = None
                    self._no_match = False
                    if not self._identifying:
                        self._status = "Listening"
                    msgs.append(
                        f"auto state SILENT -> ACTIVE_WAITING level={level:.4f} start_thr={start_thr:.4f} "
                        f"floor={(self._floor_rms or 0):.4f}"
                    )
                pass
            elif state == "ACTIVE_WAITING":
                start_thr = self._start_threshold()
                if level < start_thr:
                    if self._dip_since is None:
                        self._dip_since = now
                    elif now - self._dip_since >= DIP_TOLERANCE_S:
                        self._auto_state = "SILENT"
                        self._active_since = None
                        self._dip_since = None
                        msgs.append(f"auto state ACTIVE_WAITING -> SILENT (dip) level={level:.4f}")
                else:
                    self._dip_since = None
                if (
                    self._auto_state == "ACTIVE_WAITING"
                    and self._active_since is not None
                    and now - self._active_since >= NEW_TRACK_HOLD_S
                ):
                    self._auto_state = "PLAYING"
                    self._quiet_since = None
                    self._playing_rms = max(level, QUIET_RMS)
                    self._boundary_suppress_until = now + BOUNDARY_SUPPRESS_S
                    self._no_match_retries = 0  # new track: fresh set of no-match retries
                    if not self._identifying:
                        fire = "new_track"
                    msgs.append(
                        f"auto state ACTIVE_WAITING -> PLAYING level={level:.4f} "
                        f"playing_rms={self._playing_rms:.4f}" + (" -> identify" if fire else " (identify busy)")
                    )
            elif state == "PLAYING":
                drop_thr = self._drop_threshold()
                if level >= drop_thr:
                    self._quiet_since = None
                    if self._playing_rms is None:
                        self._playing_rms = level
                    else:
                        self._playing_rms = (1 - PLAY_EMA_ALPHA) * self._playing_rms + PLAY_EMA_ALPHA * level
                else:
                    if self._quiet_since is None:
                        self._quiet_since = now
                    elif now - self._quiet_since >= TRACK_GAP_S:
                        self._auto_state = "SILENT"
                        self._quiet_since = None
                        self._active_since = None
                        self._no_match = False
                        self._next_check_at = None  # also cancels pending no-match retries
                        self._same_retries = 0
                        self._error_retries = 0
                        self._error_retry_at = None
                        self._no_match_retries = 0
                        msgs.append(
                            f"auto state PLAYING -> SILENT (track gap) level={level:.4f} drop_thr={drop_thr:.4f} "
                            f"playing_rms={(self._playing_rms or 0):.4f}"
                        )
                # Trigger B: end-of-track timer (gapless / crossfaded / very short gaps)
                if (
                    self._auto_state == "PLAYING"
                    and self._next_check_at is not None
                    and now >= self._next_check_at
                    # the post-boundary suppression only guards the end-of-track timer of a known
                    # track; no-match retries (track is None) must not be delayed by it
                    and (self._track is None or now >= self._boundary_suppress_until)
                ):
                    if self._identifying:
                        pass
                    elif level >= QUIET_RMS:
                        fire = "end_check"
                        self._next_check_at = None
                        msgs.append(f"end-of-track timer -> identify level={level:.4f}")
                    else:
                        # silent right now (paused?): look again shortly
                        self._next_check_at = now + 5.0
            if now - self._auto_log_at >= 30.0:
                self._auto_log_at = now
                nci = round(self._next_check_at - now, 1) if self._next_check_at else None
                msgs.append(
                    f"auto heartbeat state={self._auto_state} level={level:.4f} floor={(self._floor_rms or 0):.4f} "
                    f"playing_rms={(self._playing_rms or 0):.4f} drop_thr={self._drop_threshold():.4f} "
                    f"next_check_in={nci} track={_track_label(self._track)}"
                )
        for m in msgs:
            log(m)
        return fire

    def _auto_loop(self) -> None:
        """Identify once per track, triggered by track boundaries instead of a fixed timer.

        Trigger A (gaps): adaptive relative-drop detector.
          SILENT         -> level >= start threshold (relative to room floor)  -> ACTIVE_WAITING
          ACTIVE_WAITING -> music present for NEW_TRACK_HOLD_S (6 s)          -> one identify, PLAYING
          PLAYING        -> level < drop threshold (relative to playing level)
                            continuously for TRACK_GAP_S (0.9 s)               -> SILENT
        Trigger B (gapless): Shazam offset + track duration -> one identify ~10 s after the
          estimated end of the track; same-track results back off (max 3 retries).
        """
        while not self._stop_evt.wait(AUTO_POLL_S):
            try:
                if not self.audio.listening:
                    continue
                now = time.monotonic()
                retry_kind = None
                with self._lock:
                    if self._identifying and now - self._identify_started_at > IDENTIFY_WATCHDOG_S:
                        log(
                            f"identify watchdog: kind still running after {now - self._identify_started_at:.0f}s; "
                            "abandoning it so auto-identify can continue"
                        )
                        self._identify_token += 1  # late result will be ignored
                        self._identifying = False
                        if self._error_retries < MAX_ERROR_RETRIES:
                            self._error_retries += 1
                            self._error_retry_at = now + 2.0
                    if (
                        self._auto
                        and self._error_retry_at is not None
                        and now >= self._error_retry_at
                        and not self._identifying
                    ):
                        self._error_retry_at = None
                        if self._auto_state == "PLAYING":
                            retry_kind = self._error_retry_kind
                if retry_kind:
                    level_now = self.audio.rms(LEVEL_WINDOW_S)
                    if level_now >= QUIET_RMS:
                        log(f"retrying identify after error kind={retry_kind} level={level_now:.4f}")
                        self.identify_now(retry_kind)
                if not self._auto:
                    continue
                level = self.audio.rms(LEVEL_WINDOW_S)
                fire = self._auto_step(now, level)
                if fire:
                    self.identify_now(fire)
            except Exception:
                log("auto loop error: " + traceback.format_exc())
                time.sleep(1.0)

    # ---------- state for the UI ----------
    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "listening": self.audio.listening,
                "device_id": self.audio.device_id,
                "identifying": self._identifying,
                "auto": self._auto,
                "auto_state": self._auto_state,
                "no_match": self._no_match,
                "status": self._status,
                "track": self._track,
                "mode": self.mode,
                "mode_rev": self.mode_rev,
                "theme": self.theme,
                "theme_rev": self.theme_rev,
                "theme_config_rev": self.theme_config_rev,
            }

    def get_spectrum(self) -> dict[str, Any]:
        return self.audio.spectrum()

    def list_themes(self) -> dict[str, Any]:
        """Installed packs only. A folder that is not a pack is absent from this list."""
        themes = installed_themes()
        return {"ok": True, "themes": themes, "default": default_theme_id(themes), "saved": self.theme}

    def read_theme_script(self, theme_id: str) -> dict[str, Any]:
        """The active pack's script. Refused unless that pack is installed."""
        script = theme_script(theme_id)
        if script is None:
            return {"ok": False, "error": "unknown theme"}
        return {"ok": True, "script": script}

    def set_theme(self, theme: str) -> dict[str, Any]:
        """Called by the UI when the active pack changes (or on load)."""
        theme = str(theme or "")
        if any(item["id"] == theme for item in installed_themes()):
            if self.theme != theme:
                self.theme = theme
                self._persist_app_state()
        return {"ok": True, "theme": self.theme}

    # ---------- window controls ----------
    def minimize_window(self) -> dict[str, Any]:
        if self._window and self.mode == "window":
            self._window.minimize()
        return {"ok": True}

    def toggle_fullscreen(self) -> dict[str, Any]:
        if self._window and self.mode == "window":
            self._window.toggle_fullscreen()
        return {"ok": True}

    def close_window(self) -> dict[str, Any]:
        if self.app:
            self.app.shutdown()
        else:
            self._stop_evt.set()
            self.audio.stop()
            if self._window:
                self._window.destroy()
        return {"ok": True}


def promote_tray_icon() -> None:
    """Windows 11 puts new tray icons in the hidden-icons overflow. Mark DiscPlay's icon as
    promoted so it sits on the visible part of the taskbar tray (same as the user turning
    it on in Settings > Personalisation > Taskbar > Other system tray icons)."""
    try:
        import winreg

        base = r"Control Panel\NotifyIconSettings"
        changed = 0
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(root, sub, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
                        try:
                            path = str(winreg.QueryValueEx(k, "ExecutablePath")[0])
                        except OSError:
                            continue
                        try:
                            tip = str(winreg.QueryValueEx(k, "InitialTooltip")[0])
                        except OSError:
                            tip = ""
                        exe = path.lower().rsplit("\\", 1)[-1]
                        # venv pythonw relaunches the base python.exe, so the tray icon's
                        # path is python.exe. Matching only pythonw left the icon in the
                        # hidden overflow, under the chevron.
                        if exe in ("python.exe", "pythonw.exe", "discplay.exe") and tip.startswith("DiscPlay"):
                            winreg.SetValueEx(k, "IsPromoted", 0, winreg.REG_DWORD, 1)
                            changed += 1
                            log(f"tray icon promote: {exe} tip={tip!r}")
                except OSError:
                    continue
        log(f"tray icon promote: {changed} entry(ies) set to show on the taskbar")
    except Exception:
        log("tray promote failed: " + traceback.format_exc())


# ---------------------------------------------------------------- system tray
def _menu_label(text: str, limit: int = 60) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class Tray:
    """WinForms NotifyIcon living on pywebview's WinForms UI thread (same message loop)."""

    # pywebview walks every public attribute of the JS API. Tray holds WinForms objects;
    # walking them from a background thread breaks WebView2.
    _serializable = False

    def __init__(self, api: Api, app: "App") -> None:
        import clr  # pythonnet, already loaded by pywebview

        clr.AddReference("System.Windows.Forms")
        clr.AddReference("System.Drawing")
        from System.Windows.Forms import ContextMenuStrip, NotifyIcon

        self.api = api
        self.app = app
        self.icon_handle = 0
        self.menu = ContextMenuStrip()
        self.menu.Opening += self._on_opening
        self.notify = NotifyIcon()
        self.notify.Icon = self._make_icon()
        self.notify.Text = "DiscPlay - click for menu"
        # Do not assign ContextMenuStrip: WinForms shows it from the tray without activating
        # anything, and a DiscPlay window docked into Progman is WS_EX_NOACTIVATE, so the menu
        # can fail to appear or not take focus. Both buttons are handled in MouseUp instead.
        self.notify.MouseUp += self._on_mouse_up
        self.menu.Opened += self._on_menu_opened
        self._menu_owner = self._make_menu_owner()
        promote_tray_icon()
        self.notify.Visible = True
        # The taskbar reads IsPromoted when the icon is added. A new tooltip or a
        # switch from pythonw.exe to python.exe creates an unpromoted icon in the
        # overflow. Set the flag, then add the icon again so it sits on the tray.
        promote_tray_icon()
        self.notify.Visible = False
        self.notify.Visible = True
        log(f"tray icon created on thread {threading.current_thread().name}, visible={self.notify.Visible}")
        self._rebuild()

    def _make_icon(self):
        from System import IntPtr
        from System.Drawing import Bitmap, Color, Icon, Pen, SolidBrush
        from System.Drawing.Drawing2D import SmoothingMode

        bmp = Bitmap(32, 32)
        g = None
        try:
            from System.Drawing import Graphics

            g = Graphics.FromImage(bmp)
            g.SmoothingMode = SmoothingMode.AntiAlias
            g.Clear(Color.Transparent)
            g.FillEllipse(SolidBrush(Color.FromArgb(255, 14, 17, 24)), 1, 1, 30, 30)
            g.DrawEllipse(Pen(Color.FromArgb(255, 255, 179, 71), 2.0), 2, 2, 28, 28)
            g.DrawEllipse(Pen(Color.FromArgb(255, 56, 232, 214), 1.5), 6, 6, 20, 20)
            g.FillEllipse(SolidBrush(Color.FromArgb(255, 255, 179, 71)), 12, 12, 8, 8)
        finally:
            if g is not None:
                g.Dispose()
        h = bmp.GetHicon()
        self.icon_handle = h.ToInt64()
        icon = Icon.FromHandle(h).Clone()
        bmp.Dispose()
        return icon

    def _item(self, text: str, handler=None, checked: bool | None = None, enabled: bool = True):
        from System.Windows.Forms import ToolStripMenuItem

        it = ToolStripMenuItem(text)
        if checked is not None:
            it.Checked = checked
        it.Enabled = enabled
        if handler is not None:
            def on_click(_s, _e, fn=handler):
                try:
                    fn()
                except Exception:
                    log("tray action failed: " + traceback.format_exc())
            it.Click += on_click
        return it

    def _rebuild(self) -> None:
        from System.Windows.Forms import ToolStripSeparator

        api = self.api
        items = self.menu.Items
        items.Clear()
        listening = api.audio.listening
        items.Add(self._item("Stop Listening" if listening else "Listen", self._toggle_listen))
        items.Add(self._item("Identify Now", self._identify, enabled=listening and not api._identifying and not api.manual_album_active()))
        items.Add(self._item("Auto-Identify", self._toggle_auto, checked=api._auto))
        items.Add(self._item("Set Album (Manual)…", self._open_manual_dialog))
        if api.manual_album_active():
            items.Add(self._item("Clear Manual Album (Resume Auto-ID)", api.clear_manual_album))

        dev_menu = self._item("Input Device")
        try:
            devices = api.audio.list_devices()
        except Exception:
            devices = []
        current = api.audio.device_id
        if not devices:
            dev_menu.DropDownItems.Add(self._item("No input devices", enabled=False))
        for d in devices:
            label = f"{d['name']} ({d['hostapi']})" + (" *" if d.get("default") else "")
            checked = (current == d["id"]) if current is not None else bool(d.get("default"))
            dev_menu.DropDownItems.Add(self._item(label, lambda did=d["id"]: self._choose_device(did), checked=checked))
        items.Add(dev_menu)

        theme_menu = self._item("Theme")
        themes = installed_themes()
        active_theme = api.theme if any(t["id"] == api.theme for t in themes) else default_theme_id(themes)
        if not themes:
            theme_menu.DropDownItems.Add(self._item("No themes installed", enabled=False))
        for t in themes:
            tid = t["id"]
            theme_menu.DropDownItems.Add(
                self._item(t["label"], lambda chosen=tid: self._choose_theme(chosen), checked=(tid == active_theme))
            )
        items.Add(theme_menu)
        settings_label = self._theme_settings_label()
        if settings_label:
            items.Add(self._item(settings_label, self._open_theme_settings))

        recent_menu = self._item("Recent Tracks")
        recent = api.recent_tracks()
        if not recent:
            recent_menu.DropDownItems.Add(self._item("No tracks yet", enabled=False))
        for e in recent:
            text = track_copy_text(e)
            recent_menu.DropDownItems.Add(
                self._item(_menu_label(text).replace("&", "&&"), lambda t=text: self._copy_recent(t))
            )
        items.Add(recent_menu)

        items.Add(ToolStripSeparator())
        if api.mode == "desktop":
            items.Add(self._item("Window Mode", lambda: self.app.set_mode("window")))
        else:
            items.Add(self._item("Dock to Desktop", lambda: self.app.set_mode("desktop")))
        items.Add(self._item("Exit DiscPlay", self.app.shutdown))

    def _make_menu_owner(self):
        """A tiny hidden top-level tool window that CAN become foreground, used as the
        foreground window while the tray menu is open (documented NotifyIcon menu fix)."""
        try:
            from System.Drawing import Point, Size
            from System.Windows.Forms import Form, FormBorderStyle, FormStartPosition

            f = Form()
            f.FormBorderStyle = getattr(FormBorderStyle, "None")
            f.ShowInTaskbar = False
            f.StartPosition = FormStartPosition.Manual
            f.Location = Point(-32000, -32000)
            f.Size = Size(1, 1)
            f.Opacity = 0.0
            _ = f.Handle  # force handle creation
            return f
        except Exception:
            log("tray menu owner failed: " + traceback.format_exc())
            return None

    def _native_menu_entries(self) -> list[tuple]:
        """Menu model: (label, action, checked, enabled, submenu or None)."""
        api = self.api
        listening = api.audio.listening
        entries: list[tuple] = [
            ("Stop Listening" if listening else "Listen", self._toggle_listen, None, True, None),
            ("Identify Now", self._identify, None, listening and not api._identifying and not api.manual_album_active(), None),
            ("Auto-Identify", self._toggle_auto, bool(api._auto), True, None),
            ("Set Album (Manual)…", self._open_manual_dialog, None, True, None),
        ]
        if api.manual_album_active():
            entries.append(("Clear Manual Album (Resume Auto-ID)", api.clear_manual_album, None, True, None))
        try:
            devices = api.audio.list_devices()
        except Exception:
            devices = []
        current = api.audio.device_id
        dev_sub: list[tuple] = []
        if not devices:
            dev_sub.append(("No input devices", None, None, False, None))
        for d in devices:
            label = f"{d['name']} ({d['hostapi']})" + (" *" if d.get("default") else "")
            checked = (current == d["id"]) if current is not None else bool(d.get("default"))
            dev_sub.append((label, (lambda did=d["id"]: self._choose_device(did)), checked, True, None))
        entries.append(("Input Device", None, None, True, dev_sub))
        themes = installed_themes()
        active_theme = api.theme if any(t["id"] == api.theme for t in themes) else default_theme_id(themes)
        if not themes:
            theme_sub: list[tuple] = [("No themes installed", None, None, False, None)]
        else:
            theme_sub = [
                (t["label"], (lambda chosen=t["id"]: self._choose_theme(chosen)), t["id"] == active_theme, True, None)
                for t in themes
            ]
        entries.append(("Theme", None, None, True, theme_sub))
        settings_label = self._theme_settings_label()
        if settings_label:
            entries.append((settings_label, self._open_theme_settings, None, True, None))
        recent = api.recent_tracks()
        if not recent:
            recent_sub: list[tuple] = [("No tracks yet", None, None, False, None)]
        else:
            recent_sub = []
            for e in recent:
                text = track_copy_text(e)
                recent_sub.append((_menu_label(text), (lambda t=text: self._copy_recent(t)), None, True, None))
        entries.append(("Recent Tracks", None, None, True, recent_sub))
        entries.append(("-", None, None, True, None))
        if api.mode == "desktop":
            entries.append(("Window Mode", lambda: self.app.set_mode("window"), None, True, None))
        else:
            entries.append(("Dock to Desktop", lambda: self.app.set_mode("desktop"), None, True, None))
        entries.append(("Exit DiscPlay", self.app.shutdown, None, True, None))
        return entries

    def _notify_hwnd(self) -> int:
        """HWND of the NotifyIcon message window.

        That window received the tray click, so it is allowed to become the foreground
        window. The docked DiscPlay form is WS_EX_NOACTIVATE, and TrackPopupMenu draws
        nothing when its owner cannot become foreground.
        """
        try:
            from System.Reflection import BindingFlags

            flags = getattr(BindingFlags, "NonPublic") | getattr(BindingFlags, "Instance")
            kind = self.notify.GetType()
            field = kind.GetField("window", flags)
            if field is None:
                for candidate in kind.GetFields(flags):
                    if "NativeWindow" in str(candidate.FieldType):
                        field = candidate
                        break
            native = field.GetValue(self.notify) if field is not None else None
            if native is not None:
                hwnd = int(native.Handle.ToInt64())
                if hwnd:
                    return hwnd
        except Exception:
            log("tray notify hwnd failed: " + traceback.format_exc())
        owner = self._menu_owner
        if owner is not None:
            try:
                return int(owner.Handle.ToInt64())
            except Exception:
                pass
        return int(self.api.hwnd or 0)

    def _show_native_menu(self) -> None:
        """Show the tray menu with the Win32 TrackPopupMenu API.

        The WinForms ContextMenuStrip reported Visible=True but its popup window never became
        visible in desktop-docked mode, so the menu is built and tracked natively instead.
        Call this only after the tray click's mouse message has been dispatched. Running it
        inside MouseUp makes that click close the menu immediately (cmd=0, nothing drawn).
        """
        import ctypes
        from ctypes import wintypes

        user32 = desktop_host.user32
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.CreatePopupMenu.argtypes = []
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.TrackPopupMenu.restype = ctypes.c_int
        user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
        ]
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyMenu.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND

        MF_STRING, MF_GRAYED, MF_CHECKED, MF_POPUP, MF_SEPARATOR = 0x0, 0x1, 0x8, 0x10, 0x800
        actions: dict[int, Any] = {}
        next_id = [100]

        def menu_handle(h) -> int:
            return int(ctypes.cast(h, ctypes.c_void_p).value or 0)

        def build(entries: list[tuple]):
            h = user32.CreatePopupMenu()
            for label, action, checked, enabled, sub in entries:
                if label == "-":
                    user32.AppendMenuW(h, MF_SEPARATOR, 0, None)
                elif sub is not None:
                    hs = build(sub)
                    user32.AppendMenuW(h, MF_POPUP | MF_STRING, menu_handle(hs), label)
                else:
                    flags = MF_STRING | (MF_CHECKED if checked else 0) | (0 if enabled and action else MF_GRAYED)
                    cid = next_id[0]
                    next_id[0] += 1
                    if action is not None and enabled:
                        actions[cid] = action
                    user32.AppendMenuW(h, flags, cid, label.replace("&", "&&"))
            return h

        entries = self._native_menu_entries()
        hmenu = build(entries)
        hwnd = self._notify_hwnd()
        pt = wintypes.POINT()
        got_cursor = bool(user32.GetCursorPos(ctypes.byref(pt)))
        # The tray sits on the bottom edge. Align the menu upward so it stays on screen.
        # A point at the top of the screen with bottom-align draws the menu above the screen.
        TPM_RETURNCMD, TPM_RIGHTBUTTON, TPM_BOTTOMALIGN = 0x0100, 0x0002, 0x0020
        align = TPM_BOTTOMALIGN if pt.y > 220 else 0
        desktop_host.set_menu_tracking(True)
        try:
            fg_ok = bool(user32.SetForegroundWindow(hwnd))
            cmd = user32.TrackPopupMenu(
                hmenu, TPM_RETURNCMD | TPM_RIGHTBUTTON | align, int(pt.x), int(pt.y), 0, hwnd, None
            )
            user32.PostMessageW(hwnd, 0x0000, 0, 0)
        finally:
            desktop_host.set_menu_tracking(False)
            user32.DestroyMenu(hmenu)
        fg_now = desktop_host._h(user32.GetForegroundWindow())
        log(
            f"tray native menu closed cmd={cmd} cursor=({pt.x},{pt.y}) cursor_ok={got_cursor} "
            f"fg_ok={fg_ok} hwnd={hwnd:#x} foreground={fg_now:#x}"
        )
        fn = actions.get(int(cmd)) if cmd else None
        if fn is not None:
            try:
                fn()
            except Exception:
                log("tray action failed: " + traceback.format_exc())

    def _post_menu(self) -> None:
        """Queue the menu so the tray click's mouse-up cannot close it."""
        from System import Action

        target = self._menu_owner
        if target is None and self.api.app is not None:
            target = getattr(self.api.app.window, "native", None)
        if target is None:
            self._show_native_menu()
            return
        action = Action(self._show_native_menu)
        self._menu_action = action  # keep the delegate alive until the UI thread runs it
        target.BeginInvoke(action)

    def _on_mouse_up(self, _s, e) -> None:
        try:
            from System.Windows.Forms import MouseButtons

            if e.Button not in (MouseButtons.Left, MouseButtons.Right):
                return
            log(f"tray click button={e.Button}")
            self._post_menu()
        except Exception:
            log("tray click failed: " + traceback.format_exc())

    def _on_menu_opened(self, _s, _e) -> None:
        log("tray menu opened")

    def _on_opening(self, _s, _e) -> None:
        try:
            self._rebuild()
        except Exception:
            log("tray menu rebuild failed: " + traceback.format_exc())

    # actions
    def _toggle_listen(self) -> None:
        if self.api.audio.listening:
            self.api.stop_listening()
        else:
            self.api.start_listening(self.api.audio.device_id)

    def _identify(self) -> None:
        self.api.identify_now()

    def _theme_settings_label(self) -> str | None:
        """'Theme Settings…' when the active theme declares settings, otherwise None (hidden)."""
        try:
            tid = self.api.active_theme_id()
            if not tid:
                return None
            label, schema = theme_settings_dialog.load_schema(BASE_DIR, tid)
            return "Theme Settings…" if schema else None
        except Exception:
            return None

    def _open_theme_settings(self) -> None:
        self.api.open_theme_settings_dialog()

    def _open_manual_dialog(self) -> None:
        self.api.open_manual_album_dialog()

    def _toggle_auto(self) -> None:
        self.api.set_auto_identify(not self.api._auto)

    def _choose_device(self, device_id: int) -> None:
        if self.api.audio.listening or device_id != self.api.audio.device_id:
            # switching restarts capture on the new device; if stopped, just start it there
            self.api.start_listening(device_id)

    def _copy_recent(self, text: str) -> None:
        ok = _copy_to_clipboard(text)
        log(f"tray recent track copied={ok}: {text}")

    def _choose_theme(self, theme: str) -> None:
        if not any(t["id"] == theme for t in installed_themes()):
            return
        self.api.theme = theme
        self.api._persist_app_state()
        self.api.theme_rev += 1  # the UI picks this up on its next get_state poll

    def notify_balloon(self, text: str) -> None:
        try:
            self.notify.ShowBalloonTip(4000, "DiscPlay", text, 0)
        except Exception:
            pass

    def dispose(self) -> None:
        try:
            self.notify.Visible = False
            self.notify.Dispose()
        except Exception:
            pass
        if self.icon_handle:
            try:
                import ctypes

                ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(self.icon_handle))
            except Exception:
                pass
            self.icon_handle = 0


# ---------------------------------------------------------------- app controller
class App:
    # See Tray: keep pywebview's JS walker out of the WinForms form and the exit event.
    _serializable = False

    def __init__(self, api: Api, window: webview.Window, start_mode: str) -> None:
        self.api = api
        self.window = window
        self.start_mode = start_mode
        self.shutting_down = False
        self.exit_listener: threading.Thread | None = None
        self.exit_event = None
        self.setup_started = False
        self.setup_done = False
        self._setup_wait_started = False
        self._setup_timer = None
        self._setup_tick = None
        self._arm_action = None
        self._ui_actions: set[Any] = set()
        self._webview_wait_started = 0.0
        api.app = self

    def create_exit_event(self) -> None:
        try:
            import clr

            clr.AddReference("System")
            from System.Threading import EventWaitHandle, EventResetMode

            self.exit_event = EventWaitHandle(False, EventResetMode.AutoReset, EXIT_EVENT_NAME)
            # drop any stale signal left over from replacing an older instance
            while self.exit_event.WaitOne(0):
                pass
        except Exception:
            log("exit event unavailable: " + traceback.format_exc())

    # -- UI thread helpers
    def _on_ui(self, fn) -> None:
        """Run fn on the WinForms UI thread.

        Control.Invoke blocks inside a pythonnet call until the UI thread has run fn.
        On a cold start that thread is still inside pywebview's Show(), before
        Application.Run, so the posted call is never dispatched and this wait never
        returns (08:41). If the call does get in, the waiter still holds the pythonnet
        transition while fn touches WinForms again, which deadlocks tray setup (01:08,
        hwnd was logged, the icon never was). BeginInvoke only posts. The wait is a
        Python event, so the GIL and the .NET transition are released before fn runs.
        """
        form = getattr(self.window, "native", None)
        if form is None:
            fn()
            return
        try:
            from System import Action

            if not form.InvokeRequired:
                fn()
                return
            done = threading.Event()
            error: list[BaseException] = []

            def wrapper():
                try:
                    fn()
                except BaseException as exc:
                    error.append(exc)
                finally:
                    done.set()
                    self._ui_actions.discard(action)

            action = Action(wrapper)
            self._ui_actions.add(action)
            form.BeginInvoke(action)
        except Exception:
            log("UI-thread dispatch failed: " + traceback.format_exc())
            raise
        if not done.wait(8):
            log("UI-thread dispatch still waiting")
            done.wait()
        if error:
            raise error[0]

    def on_shown(self) -> None:
        # pywebview fires 'shown' from Form.Shown, which runs inside Show() before
        # Application.Run. Setup has to stay off that stack: a NotifyIcon needs the
        # real message loop, and anything synchronous here deadlocks WebView2.
        log("shown event received")
        if self.shutting_down or self.setup_started or self._setup_wait_started:
            return
        self._setup_wait_started = True
        threading.Thread(target=self._wait_and_arm_setup, name="discplay-setup", daemon=True).start()

    def _wait_and_arm_setup(self) -> None:
        next_log = time.monotonic() + 5.0
        while not self.shutting_down and not self.setup_started:
            hwnd = desktop_host.pumping_top_level("DiscPlay")
            if hwnd:
                try:
                    self._post_arm_setup()
                    log("ui thread is pumping; setup armed")
                    return
                except Exception:
                    log("setup arm failed: " + traceback.format_exc())
            if time.monotonic() >= next_log:
                log("waiting for the WinForms message loop")
                next_log = time.monotonic() + 5.0
            time.sleep(0.05)

    def _post_arm_setup(self) -> None:
        form = getattr(self.window, "native", None)
        if form is None:
            raise RuntimeError("DiscPlay form is not created yet")
        from System import Action

        action = Action(self._arm_setup)
        self._arm_action = action  # keep the delegate alive until the UI thread runs it
        form.BeginInvoke(action)

    def _stop_setup_timer(self) -> None:
        timer = self._setup_timer
        self._setup_timer = None
        self._setup_tick = None
        if timer is None:
            return
        try:
            timer.Stop()
            timer.Dispose()
        except Exception:
            pass

    def _webview_ready(self) -> bool:
        """True once Edge has created CoreWebView2. Docking before that crashes the browser."""
        form = getattr(self.window, "native", None)
        browser = getattr(form, "browser", None) if form is not None else None
        web = getattr(browser, "webview", None) if browser is not None else None
        if web is None:
            return False
        try:
            return web.CoreWebView2 is not None
        except Exception:
            return False

    def _start_setup_timer(self) -> None:
        from System.Windows.Forms import Timer

        timer = Timer()
        timer.Interval = 50

        def tick(_s, _e):
            self._arm_setup()

        self._setup_tick = tick
        timer.Tick += tick
        timer.Start()
        self._setup_timer = timer

    def _arm_setup(self) -> None:
        """UI thread. Setup runs from Application.Run, after WebView2 has a controller.

        Show()'s nested pump and a synchronous wait for the controller are the cold-start
        deadlock. A timer just comes back later, so the controller's own completion can run.
        """
        if self.shutting_down or self.setup_started:
            self._stop_setup_timer()
            return
        from System.Windows.Forms import Application

        if self._webview_wait_started == 0.0:
            self._webview_wait_started = time.monotonic()
        loop_running = bool(Application.MessageLoop)
        web_ready = self._webview_ready() if loop_running else False
        waited = time.monotonic() - self._webview_wait_started
        if loop_running and (web_ready or waited > 15.0):
            if not web_ready:
                log("webview still initializing after 15s; continuing setup")
            self._stop_setup_timer()
            self._setup_ui()
            return
        if self._setup_timer is None:
            self._start_setup_timer()
            log("setup deferred until Application.Run" if not loop_running else "setup deferred until WebView2 is ready")

    def _setup_ui(self) -> None:
        if self.setup_started or self.shutting_down:
            return
        self.setup_started = True
        try:
            self.api.hwnd = desktop_host.find_window_hwnd(self.window, "DiscPlay", timeout=5.0)
            log(f"setup on UI thread, hwnd={self.api.hwnd:#x}")
            form = getattr(self.window, "native", None)
            try:
                self.api.tray = Tray(self.api, self)
            except Exception:
                log("tray failed: " + traceback.format_exc())
            if self.start_mode == "desktop":
                self._dock()
            try:
                if form is not None:
                    form.Opacity = 1
                    form.Show()
                    form.Visible = True
                    web = getattr(getattr(form, "browser", None), "webview", None)
                    if web is not None:
                        web.Visible = True
                    # Focus only after CoreWebView2 exists. The old Form.Shown Focus() ran
                    # inside Show(), before Application.Run, and waited forever on a cold start.
                    if self._webview_ready():
                        try:
                            form.browser.webview.Focus()
                        except Exception:
                            log("webview focus failed: " + traceback.format_exc())
                    # Desktop mode is WS_EX_NOACTIVATE and must not take foreground.
                    if self.start_mode != "desktop":
                        form.Activate()
            except Exception:
                log("form.Show failed: " + traceback.format_exc())
            if self.api.hwnd:
                desktop_host.show_window(self.api.hwnd)
            if self.start_mode == "desktop" and self.api.mode == "desktop":
                desktop_host.reapply_dock_visuals(self.api.hwnd)
            log("visibility: " + str(desktop_host.describe_visibility(self.api.hwnd)))
            if self.start_mode == "desktop":
                # opening the audio device can block; never do it on the WinForms UI thread,
                # or the tray menu and window messages stop responding
                def start_audio():
                    want_dev = self.api._saved_device_id
                    res = self.api.start_listening(want_dev)
                    if not res.get("ok") and want_dev is not None:
                        log(f"saved device {want_dev} unavailable ({res.get('error')}); falling back to default")
                        res = self.api.start_listening(None)
                    log(f"auto-start listening: {res}")
                threading.Thread(target=start_audio, name="discplay-autostart-audio", daemon=True).start()
            # keep checking that the docked window stays visible (e.g. if something hides it)
            self.setup_done = True
            threading.Thread(target=self._visibility_watch, name="discplay-visible-watch", daemon=True).start()
        except Exception:
            log("setup failed: " + traceback.format_exc())

    def _visibility_watch(self) -> None:
        for delay in (1.0, 2.0, 4.0, 8.0):
            time.sleep(delay)
            if self.shutting_down:
                return
            try:
                v = desktop_host.describe_visibility(self.api.hwnd)
                if not v.get("visible"):
                    log(f"window was hidden ({v}); showing it again")
                    def reshow():
                        form = getattr(self.window, "native", None)
                        if form is not None:
                            form.Show()
                            form.Visible = True
                        desktop_host.show_window(self.api.hwnd)
                        if self.api.mode == "desktop":
                            desktop_host.reapply_dock_visuals(self.api.hwnd)
                    self._on_ui(reshow)
                if self.api.tray is not None and not self.api.tray.notify.Visible:
                    log("tray icon was hidden; showing it again")
                    self._on_ui(lambda: setattr(self.api.tray.notify, "Visible", True))
            except Exception:
                log("visibility watch failed: " + traceback.format_exc())
        try:
            log("visibility check: " + str(desktop_host.describe_visibility(self.api.hwnd))
                + f" tray_visible={self.api.tray.notify.Visible if self.api.tray else None}")
        except Exception:
            pass

    def _dock(self) -> bool:
        res = desktop_host.attach_to_desktop(self.api.hwnd, on_destroyed=self._on_desktop_destroyed)
        log(f"attach_to_desktop: {res}")
        if res.get("ok"):
            self.api.mode = "desktop"
        else:
            self.api.mode = "window"
            if self.api.tray:
                self.api.tray.notify_balloon("Could not dock to the desktop; running in Window Mode.")
        self.api.mode_rev += 1
        return bool(res.get("ok"))

    def _on_desktop_destroyed(self) -> None:
        # Explorer rebuilt the desktop and took our child window with it
        log("desktop window was destroyed by Explorer; exiting")
        self.shutdown()

    def set_mode(self, mode: str) -> None:
        def apply():
            if self.shutting_down or mode == self.api.mode:
                return
            if mode == "desktop":
                self._dock()
            else:
                res = desktop_host.detach_from_desktop(self.api.hwnd, WINDOW_WIDTH, WINDOW_HEIGHT)
                log(f"detach_from_desktop: {res}")
                self.api.mode = "window"
                self.api.mode_rev += 1
                form = getattr(self.window, "native", None)
                try:
                    if form is not None:
                        form.ShowInTaskbar = True
                        form.Activate()
                except Exception:
                    pass
        self._on_ui(apply)

    def _start_exit_listener(self) -> None:
        """Lets a second launch (or a test) ask this instance to exit cleanly."""
        try:
            from System.Threading import EventWaitHandle, EventResetMode
        except Exception:
            try:
                import clr

                clr.AddReference("System")
                from System.Threading import EventWaitHandle, EventResetMode
            except Exception:
                return
        ev = self.exit_event
        if ev is None:
            self.create_exit_event()
            ev = self.exit_event
        if ev is None:
            return

        def wait():
            log("exit listener waiting")
            while not self.shutting_down:
                if ev.WaitOne(500):
                    log("exit requested via event")
                    self.shutdown()
                    return

        self.exit_listener = threading.Thread(target=wait, name="discplay-exit-listener", daemon=True)
        self.exit_listener.start()

    def shutdown(self) -> None:
        if self.shutting_down:
            return
        self.shutting_down = True
        log("shutdown")
        self.api._stop_evt.set()
        try:
            self.api.audio.stop()
        except Exception:
            pass
        if self.api.tray:
            self._on_ui(self.api.tray.dispose)

        def close():
            try:
                desktop_host.cleanup_desktop()
            except Exception:
                log("cleanup failed: " + traceback.format_exc())
            try:
                self.window.destroy()
            except Exception:
                log("destroy failed: " + traceback.format_exc())

        self._on_ui(close)

    def on_closed(self) -> None:
        self.shutting_down = True
        self.api._stop_evt.set()
        try:
            self.api.audio.stop()
        except Exception:
            pass
        if self.api.tray:
            try:
                self.api.tray.dispose()
            except Exception:
                pass
        try:
            desktop_host.cleanup_desktop()
        except Exception:
            pass
        log("closed")


def _discplay_pids() -> list[int]:
    """PIDs of other DiscPlay processes (python main.py or DiscPlay.exe; never touches other apps)."""
    import subprocess

    me = os.getpid()
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { (($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') "
             "-and $_.CommandLine -match 'main\\.py' -and $_.CommandLine -notmatch 'VoiceStudio') "
             "-or $_.Name -eq 'DiscPlay.exe' } | "
             "ForEach-Object { $_.ProcessId }"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except Exception:
        return []
    pids = []
    for line in out.split():
        try:
            pid = int(line)
        except ValueError:
            continue
        if pid != me:
            pids.append(pid)
    # exclude our own parent launcher (venv pythonw starts the base pythonw)
    try:
        import ctypes

        parent = _parent_pid(me)
        if parent in pids:
            pids.remove(parent)
    except Exception:
        pass
    return pids


def _parent_pid(pid: int) -> int:
    import ctypes
    from ctypes import wintypes

    class PE32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_char * 260)]

    k = ctypes.windll.kernel32
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    pe = PE32()
    pe.dwSize = ctypes.sizeof(PE32)
    parent = 0
    if k.Process32First(snap, ctypes.byref(pe)):
        while True:
            if pe.th32ProcessID == pid:
                parent = pe.th32ParentProcessID
                break
            if not k.Process32Next(snap, ctypes.byref(pe)):
                break
    k.CloseHandle(snap)
    return parent


def replace_existing_instance() -> None:
    """Single instance: ask an older DiscPlay to exit cleanly and wait for it to go away."""
    import ctypes

    others = _discplay_pids()
    if not others:
        return
    log(f"another DiscPlay instance is running: {others}; asking it to exit")
    try:
        import clr

        clr.AddReference("System")
        from System.Threading import EventWaitHandle

        ev = EventWaitHandle.OpenExisting(EXIT_EVENT_NAME)
        ev.Set()
    except Exception as exc:
        log(f"could not signal old instance: {exc}")
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        if not [p for p in _discplay_pids() if p in others]:
            log("old DiscPlay instance exited")
            return
        time.sleep(0.25)
    for pid in _discplay_pids():
        if pid in others:
            try:
                h = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid)
                if h:
                    ctypes.windll.kernel32.TerminateProcess(h, 0)
                    ctypes.windll.kernel32.CloseHandle(h)
                    log(f"old DiscPlay pid {pid} did not exit in time; terminated")
            except Exception:
                pass
    time.sleep(0.5)
    try:
        desktop_host.cleanup_desktop()
    except Exception:
        pass


def _patch_pywebview_shown() -> None:
    """Do not call WebView2.Focus() from Form.Shown.

    pywebview shows a hidden window with Show() before Application.Run, and Form.Shown
    focuses the WebView2. On a cold browser start Focus() waits for the controller,
    the controller's completion is posted to this same thread, and Show() never
    returns — so the message loop never starts and every Control.Invoke hangs.
    DiscPlay focuses nothing at startup: desktop mode is WS_EX_NOACTIVATE, and window
    mode activates the form later from _setup_ui once Application.Run is up.
    """
    import webview.platforms.winforms as winforms

    form_cls = winforms.BrowserView.BrowserForm
    if getattr(form_cls, "_discplay_shown_patched", False):
        return

    def on_shown(self, *_args):
        if not winforms.is_cef:
            self.shown.set()

    form_cls.on_shown = on_shown
    form_cls._discplay_shown_patched = True


def main() -> None:
    args = sys.argv[1:]
    if "--exit" in args:
        # ask a running DiscPlay to exit cleanly (tray removed, desktop repainted)
        try:
            from System.Threading import EventWaitHandle  # noqa: F401
        except Exception:
            pass
        import clr

        clr.AddReference("System")
        from System.Threading import EventWaitHandle

        try:
            ev = EventWaitHandle.OpenExisting(EXIT_EVENT_NAME)
            ev.Set()
            print("exit signal sent")
        except Exception as exc:
            print(f"no running DiscPlay found ({exc})")
        return

    start_mode = "window" if "--window" in args else "desktop"
    log(f"start pid={os.getpid()} mode={start_mode}")
    api = Api(start_mode)
    app_holder: dict[str, Any] = {}
    replace_existing_instance()
    window = webview.create_window(
        "DiscPlay",
        url=str(UI_FILE),
        js_api=api,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(640, 360),
        frameless=True,
        easy_drag=False,  # drag only from the title bar (.pywebview-drag-region) so buttons stay clickable
        resizable=True,
        background_color="#0B0D10",
        hidden=True,  # shown after docking so the window never flashes on top of the desktop
    )
    api.bind(window)
    app = App(api, window, start_mode)
    app.create_exit_event()
    app._start_exit_listener()
    window.events.shown += app.on_shown

    def boot_fallback():
        # safety net: if 'shown' never arrives, still set up tray + docking
        fired = window.events.shown.wait(15)
        time.sleep(1.5)
        if app.shutting_down or app.setup_done or app.setup_started:
            return
        log(f"shown event {'fired' if fired else 'did not fire'}; running setup from fallback")
        app.on_shown()

    threading.Thread(target=boot_fallback, name="discplay-boot-fallback", daemon=True).start()
    window.events.closed += app.on_closed
    _patch_pywebview_shown()
    try:
        webview.start(debug="--debug" in args)
    finally:
        try:
            desktop_host.cleanup_desktop()
        except Exception:
            pass
        log("process end")


if getattr(sys, "frozen", False):
    # --noconsole build has no console: sys.stdout/sys.stderr are None.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        log("fatal: " + traceback.format_exc())
        raise
