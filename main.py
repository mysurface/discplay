"""DiscPlay - frameless Windows now-playing display (base)."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any

import webview

from audio import AudioEngine
from recognizer import identify

BASE_DIR = Path(__file__).resolve().parent
UI_FILE = BASE_DIR / "ui" / "index.html"

AUTO_INTERVAL_S = 25.0
QUIET_RMS = 0.004  # below this the room is treated as silent; never query Shazam


class Api:
    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self.audio = AudioEngine()
        self._lock = threading.Lock()
        self._track: dict[str, Any] | None = None
        self._status = "Idle"
        self._identifying = False
        self._last_identify = time.time()  # first auto-identify after AUTO_INTERVAL_S of listening
        self._auto = True
        self._stop_evt = threading.Event()
        self._auto_thread = threading.Thread(target=self._auto_loop, daemon=True)
        self._auto_thread.start()

    def bind(self, window: webview.Window) -> None:
        self._window = window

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
        return res

    def stop_listening(self) -> dict[str, Any]:
        res = self.audio.stop()
        with self._lock:
            self._status = "Stopped"
        return res

    def set_auto_identify(self, enabled: bool) -> dict[str, Any]:
        self._auto = bool(enabled)
        return {"ok": True, "auto": self._auto}

    # ---------- identification ----------
    def identify_now(self) -> dict[str, Any]:
        if not self.audio.listening:
            return {"ok": False, "error": "Not listening. Press Listen first."}
        with self._lock:
            if self._identifying:
                return {"ok": False, "error": "Already identifying."}
            self._identifying = True
            self._status = "Identifying..."
        threading.Thread(target=self._identify_worker, daemon=True).start()
        return {"ok": True, "started": True}

    def _identify_worker(self) -> None:
        try:
            pcm, rate = self.audio.latest(10.0)
            result = identify(pcm, rate, seconds=10.0)
            with self._lock:
                self._last_identify = time.time()
                if result.get("matched"):
                    self._track = result
                    self._status = "Matched"
                elif result.get("ok"):
                    self._status = "No match"
                else:
                    self._status = result.get("error") or "Identify failed"
        except Exception as exc:
            with self._lock:
                self._status = f"Identify error: {exc}"
        finally:
            with self._lock:
                self._identifying = False

    def _auto_loop(self) -> None:
        while not self._stop_evt.wait(1.0):
            if not self._auto or not self.audio.listening:
                continue
            with self._lock:
                busy = self._identifying
                since = time.time() - self._last_identify
            if busy or since < AUTO_INTERVAL_S:
                continue
            if self.audio.rms(2.0) < QUIET_RMS:
                with self._lock:
                    if not self._identifying:
                        self._status = "Listening (quiet)"
                continue
            self.identify_now()

    # ---------- state for the UI ----------
    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "listening": self.audio.listening,
                "device_id": self.audio.device_id,
                "identifying": self._identifying,
                "auto": self._auto,
                "status": self._status,
                "track": self._track,
            }

    def get_spectrum(self) -> dict[str, Any]:
        return self.audio.spectrum()

    # ---------- window controls ----------
    def minimize_window(self) -> dict[str, Any]:
        if self._window:
            self._window.minimize()
        return {"ok": True}

    def toggle_fullscreen(self) -> dict[str, Any]:
        if self._window:
            self._window.toggle_fullscreen()
        return {"ok": True}

    def close_window(self) -> dict[str, Any]:
        self._stop_evt.set()
        self.audio.stop()
        if self._window:
            self._window.destroy()
        return {"ok": True}


def main() -> None:
    api = Api()
    window = webview.create_window(
        "DiscPlay",
        url=str(UI_FILE),
        js_api=api,
        width=920,
        height=540,
        min_size=(640, 400),
        frameless=True,
        easy_drag=False,  # drag only from the title bar (.pywebview-drag-region) so buttons stay clickable
        resizable=True,
        background_color="#1b1410",
    )
    api.bind(window)

    def on_closed() -> None:
        api._stop_evt.set()
        api.audio.stop()

    window.events.closed += on_closed
    webview.start(debug="--debug" in sys.argv)


if __name__ == "__main__":
    main()
