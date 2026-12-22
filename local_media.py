"""Local photo scanning and a locked-down localhost image server for DiscPlay themes.

Used by the Photo Slideshow theme (and any future theme that shows local photos).

- scan_images(): walks a folder and keeps only files that are really readable images.
  Videos, Apple .AAE / .XMP / .THM sidecars, hidden/system files and corrupt files are ignored.
  Width/height are the true *displayed* size (EXIF orientation 5-8 swaps them), read from the
  header only, so the Landscape / Portrait filter is right for rotated iPhone photos.
- MediaServer: read-only HTTP server on 127.0.0.1, random port. It serves ONLY images that the
  latest scan registered, addressed by an opaque id, and only with the session token in the URL.
  HEIC/HEIF and EXIF-rotated images are transposed, capped to 3840 px and returned as JPEG;
  plain web images are streamed as they are. A small LRU keeps the last converted images.
"""
from __future__ import annotations

import io
import os
import secrets
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic", ".heif"}
HEIF_EXTS = {".heic", ".heif"}
VIDEO_EXTS = {
    ".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".3gp", ".3g2", ".wmv", ".mpg", ".mpeg", ".mts", ".m2ts", ".flv",
}
SIDECAR_EXTS = {".aae", ".xmp", ".thm", ".json", ".ini", ".db", ".txt"}
JUNK_NAMES = {"thumbs.db", ".ds_store", "desktop.ini", "ehthumbs.db"}
MAX_EDGE = 3840
JPEG_QUALITY = 90
LRU_ITEMS = 6
LRU_BYTES = 96 * 1024 * 1024
SCAN_CACHE_TTL_S = 20.0

_heif_state: dict[str, Any] = {"tried": False, "ok": False}


def heif_available() -> bool:
    if not _heif_state["tried"]:
        _heif_state["tried"] = True
        try:
            import pillow_heif  # type: ignore

            pillow_heif.register_heif_opener()
            _heif_state["ok"] = True
        except Exception:
            _heif_state["ok"] = False
    return bool(_heif_state["ok"])


def _is_hidden_or_system(entry: os.DirEntry) -> bool:
    name = entry.name
    if name.startswith(".") or name.startswith("._"):
        return True
    if name.lower() in JUNK_NAMES:
        return True
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        if attrs & 0x2 or attrs & 0x4:  # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM
            return True
    except Exception:
        pass
    return False


def _oriented_size(path: Path) -> tuple[int, int] | None:
    """(width, height) after EXIF orientation, or None if the file is not a readable image."""
    from PIL import Image

    try:
        if path.stat().st_size <= 0:
            return None
        with Image.open(path) as im:
            w, h = im.size
            fmt = (im.format or "").upper()
            try:
                orient = int(im.getexif().get(0x0112, 1) or 1)
            except Exception:
                orient = 1
        if w <= 0 or h <= 0:
            return None
        if fmt not in {"JPEG", "PNG", "WEBP", "BMP", "GIF", "HEIF", "MPO"}:
            return None
        if orient in (5, 6, 7, 8):
            w, h = h, w
        return int(w), int(h)
    except Exception:
        return None


_scan_cache: dict[tuple[str, bool], tuple[float, dict[str, Any]]] = {}
_scan_lock = threading.Lock()


def scan_images(folder: str, recursive: bool = True, use_cache: bool = True) -> dict[str, Any]:
    """Return {"ok", "root", "images": [{path, name, width, height, orientation}], "ignored": {...}, "error"}."""
    folder = str(folder or "").strip().strip('"')
    if not folder:
        return {"ok": False, "root": "", "images": [], "ignored": {}, "error": "no folder"}
    root = Path(folder).expanduser()
    if not root.is_dir():
        return {"ok": False, "root": str(root), "images": [], "ignored": {}, "error": "folder not found"}
    key = (os.path.normcase(str(root.resolve())), bool(recursive))
    now = time.monotonic()
    if use_cache:
        with _scan_lock:
            hit = _scan_cache.get(key)
        if hit and now - hit[0] < SCAN_CACHE_TTL_S:
            return hit[1]

    heif_available()
    images: list[dict[str, Any]] = []
    ignored = {"video": 0, "sidecar": 0, "hidden": 0, "unreadable": 0, "other": 0}
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except Exception:
            continue
        for e in entries:
            try:
                if _is_hidden_or_system(e):
                    ignored["hidden"] += 1
                    continue
                if e.is_dir(follow_symlinks=False):
                    if recursive:
                        stack.append(Path(e.path))
                    continue
                if not e.is_file(follow_symlinks=False):
                    continue
            except Exception:
                continue
            ext = os.path.splitext(e.name)[1].lower()
            if ext in VIDEO_EXTS:
                ignored["video"] += 1
                continue
            if ext not in IMAGE_EXTS:
                if ext in SIDECAR_EXTS:
                    ignored["sidecar"] += 1
                else:
                    ignored["other"] += 1
                continue
            if ext in HEIF_EXTS and not heif_available():
                ignored["unreadable"] += 1
                continue
            size = _oriented_size(Path(e.path))
            if size is None:
                ignored["unreadable"] += 1
                continue
            w, h = size
            orient = "portrait" if h > w else ("landscape" if w > h else "square")
            images.append({"path": e.path, "name": e.name, "width": w, "height": h, "orientation": orient})
    images.sort(key=lambda it: it["path"].lower())
    result = {"ok": True, "root": str(root), "images": images, "ignored": ignored, "error": ""}
    with _scan_lock:
        _scan_cache[key] = (now, result)
    return result


def filter_orientation(images: list[dict[str, Any]], orientation: str) -> list[dict[str, Any]]:
    o = str(orientation or "both").lower()
    if o == "landscape":
        return [i for i in images if i["orientation"] != "portrait"]
    if o == "portrait":
        return [i for i in images if i["orientation"] == "portrait"]
    return list(images)


class _Handler(BaseHTTPRequestHandler):
    server_version = "DiscPlayMedia/1"
    sys_version = ""

    def log_message(self, *_a: Any) -> None:  # keep discplay quiet
        return

    def do_GET(self) -> None:  # noqa: N802
        srv: MediaServer = self.server.owner  # type: ignore[attr-defined]
        try:
            parts = [p for p in urlsplit(self.path).path.split("/") if p]
            # /m/<token>/<id>
            if len(parts) != 3 or parts[0] != "m" or not secrets.compare_digest(parts[1], srv.token):
                self.send_error(404)
                return
            path = srv.lookup(parts[2])
            if path is None:
                self.send_error(404)
                return
            data, ctype = srv.render(path)
            if data is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:
            srv.log(f"media server error: {exc}")
            try:
                self.send_error(500)
            except Exception:
                pass

    do_HEAD = None  # type: ignore[assignment]


class MediaServer:
    def __init__(self, log: Callable[[str], None] | None = None) -> None:
        self.log = log or (lambda _m: None)
        self.token = secrets.token_urlsafe(18)
        self._lock = threading.Lock()
        self._allowed: dict[str, str] = {}
        self._ids: dict[str, str] = {}
        self._lru: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
        self._lru_bytes = 0
        self._httpd: ThreadingHTTPServer | None = None
        self.port = 0

    # ---------- lifecycle ----------
    def start(self) -> None:
        if self._httpd is not None:
            return
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        httpd.daemon_threads = True
        httpd.owner = self  # type: ignore[attr-defined]
        self._httpd = httpd
        self.port = int(httpd.server_address[1])
        threading.Thread(target=httpd.serve_forever, name="discplay-media", daemon=True).start()
        self.log(f"media server listening on 127.0.0.1:{self.port}")

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None

    # ---------- allowlist ----------
    def register(self, paths: list[str], replace: bool = True) -> list[str]:
        """Allow these scanned files and return their opaque ids."""
        out: list[str] = []
        with self._lock:
            if replace:
                self._allowed = {}
                self._ids = {}
            for p in paths:
                rp = os.path.normcase(os.path.abspath(p))
                iid = self._ids.get(rp)
                if iid is None:
                    iid = secrets.token_hex(8)
                    self._ids[rp] = iid
                    self._allowed[iid] = p
                out.append(iid)
        return out

    def lookup(self, iid: str) -> str | None:
        with self._lock:
            return self._allowed.get(iid)

    def url(self, iid: str) -> str:
        return f"http://127.0.0.1:{self.port}/m/{self.token}/{iid}"

    # ---------- rendering ----------
    def render(self, path: str) -> tuple[bytes | None, str]:
        p = Path(path)
        ext = p.suffix.lower()
        try:
            st = p.stat()
        except Exception:
            return None, ""
        cache_key = f"{os.path.normcase(str(p))}|{st.st_mtime_ns}|{st.st_size}"
        with self._lock:
            hit = self._lru.get(cache_key)
            if hit is not None:
                self._lru.move_to_end(cache_key)
                return hit
        try:
            data, ctype = self._build(p, ext)
        except Exception as exc:
            self.log(f"media server: cannot render {p.name}: {exc}")
            return None, ""
        if data is None:
            return None, ""
        with self._lock:
            if cache_key not in self._lru:
                self._lru[cache_key] = (data, ctype)
                self._lru_bytes += len(data)
                while len(self._lru) > LRU_ITEMS or (self._lru_bytes > LRU_BYTES and len(self._lru) > 1):
                    _k, (old, _c) = self._lru.popitem(last=False)
                    self._lru_bytes -= len(old)
        return data, ctype

    def _build(self, p: Path, ext: str) -> tuple[bytes | None, str]:
        from PIL import Image, ImageOps

        heif_available()
        direct_types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
                        ".bmp": "image/bmp", ".gif": "image/gif"}
        with Image.open(p) as im:
            try:
                orient = int(im.getexif().get(0x0112, 1) or 1)
            except Exception:
                orient = 1
            needs_convert = ext in HEIF_EXTS or orient not in (0, 1)
            if not needs_convert and ext in direct_types:
                return p.read_bytes(), direct_types[ext]
            im = ImageOps.exif_transpose(im)
            if getattr(im, "n_frames", 1) > 1 and ext == ".gif":
                return p.read_bytes(), "image/gif"
            if max(im.size) > MAX_EDGE:
                im.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
            has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
            buf = io.BytesIO()
            if has_alpha and ext not in HEIF_EXTS:
                im.convert("RGBA").save(buf, "PNG", optimize=False)
                return buf.getvalue(), "image/png"
            if im.mode != "RGB":
                im = im.convert("RGB")
            im.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=False)
            return buf.getvalue(), "image/jpeg"
