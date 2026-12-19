"""Live input capture, ring buffer and spectrum analysis for DiscPlay."""
from __future__ import annotations

import threading
from typing import Any

import numpy as np
import sounddevice as sd

BUFFER_SECONDS = 20.0  # Shazam uses the last 6–10 s; a miss can send the last 15 s to AudioTag
BANDS = 32
WAVE_POINTS = 128
FFT_SIZE = 4096


def _clean_name(name: str) -> str:
    return " ".join(str(name).replace("\r", " ").replace("\n", " ").split())


class AudioEngine:
    """Captures mono audio from one input device into a ring buffer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stream: sd.InputStream | None = None
        self._device_id: int | None = None
        self._rate = 44100
        self._buf = np.zeros(int(self._rate * BUFFER_SECONDS), dtype=np.float32)
        self._write = 0
        self._filled = 0
        self._smooth = np.zeros(BANDS, dtype=np.float32)
        self._rms = 0.0
        self._listening = False
        self._error: str | None = None

    # ---------- devices ----------
    def list_devices(self) -> list[dict[str, Any]]:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
        default_in = None
        try:
            default_in = int(sd.default.device[0])
        except Exception:
            pass
        out: list[dict[str, Any]] = []
        for i, d in enumerate(devices):
            if int(d["max_input_channels"]) <= 0:
                continue
            out.append({
                "id": i,
                "name": _clean_name(d["name"]),
                "hostapi": hostapis[int(d["hostapi"])]["name"],
                "channels": int(d["max_input_channels"]),
                "samplerate": int(d["default_samplerate"]),
                "default": i == default_in,
            })
        return out

    # ---------- lifecycle ----------
    def start(self, device_id: int | None = None) -> dict[str, Any]:
        self.stop()
        try:
            if device_id is None or device_id == "" or int(device_id) < 0:
                device_id = None
            else:
                device_id = int(device_id)
            info = sd.query_devices(device_id, "input")
            rate = int(info["default_samplerate"]) or 44100
            stream = sd.InputStream(
                device=device_id,
                channels=1,
                samplerate=rate,
                dtype="float32",
                latency="low",
                callback=self._callback,
            )
            with self._lock:
                self._rate = rate
                self._buf = np.zeros(max(int(rate * BUFFER_SECONDS), FFT_SIZE), dtype=np.float32)
                self._write = 0
                self._filled = 0
                self._smooth[:] = 0
                self._rms = 0.0
                self._error = None
                self._device_id = device_id if device_id is not None else int(info.get("index", -1))
            stream.start()
            self._stream = stream
            self._listening = True
            return {"ok": True, "device_id": self._device_id, "samplerate": rate}
        except Exception as exc:  # device busy, unplugged, unsupported rate...
            self._listening = False
            self._stream = None
            self._error = str(exc)
            return {"ok": False, "error": str(exc)}

    def stop(self) -> dict[str, Any]:
        stream, self._stream = self._stream, None
        self._listening = False
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        with self._lock:
            self._smooth[:] = 0
            self._rms = 0.0
        return {"ok": True}

    # ---------- capture ----------
    def _callback(self, indata, frames, time_info, status) -> None:  # PortAudio thread
        mono = np.asarray(indata[:, 0] if indata.ndim == 2 else indata, dtype=np.float32)
        with self._lock:
            n = len(mono)
            cap = len(self._buf)
            if n >= cap:
                self._buf[:] = mono[-cap:]
                self._write = 0
                self._filled = cap
                return
            end = self._write + n
            if end <= cap:
                self._buf[self._write:end] = mono
            else:
                first = cap - self._write
                self._buf[self._write:] = mono[:first]
                self._buf[: n - first] = mono[first:]
            self._write = end % cap
            self._filled = min(cap, self._filled + n)

    def latest(self, seconds: float | None = None) -> tuple[np.ndarray, int]:
        """Return the most recent audio (chronological) and its sample rate."""
        with self._lock:
            cap = len(self._buf)
            filled = self._filled
            rate = self._rate
            if filled == 0:
                return np.zeros(0, dtype=np.float32), rate
            if filled < cap:
                data = self._buf[:filled].copy()
            else:
                data = np.concatenate((self._buf[self._write:], self._buf[: self._write]))
        if seconds is not None:
            need = int(rate * seconds)
            if len(data) > need:
                data = data[-need:]
        return data, rate

    def rms(self, seconds: float = 1.0) -> float:
        data, _ = self.latest(seconds)
        if len(data) == 0:
            return 0.0
        return float(np.sqrt(np.mean(np.square(data))))

    # ---------- analysis ----------
    def spectrum(self) -> dict[str, Any]:
        data, rate = self.latest(0.25)
        bands = np.zeros(BANDS, dtype=np.float32)
        wave = np.zeros(WAVE_POINTS, dtype=np.float32)
        rms = 0.0
        if self._listening and len(data) >= 256:
            rms = float(np.sqrt(np.mean(np.square(data))))
            chunk = data[-FFT_SIZE:] if len(data) >= FFT_SIZE else np.pad(data, (FFT_SIZE - len(data), 0))
            windowed = chunk * np.hanning(FFT_SIZE).astype(np.float32)
            mag = np.abs(np.fft.rfft(windowed)) / (FFT_SIZE / 4.0)
            freqs = np.fft.rfftfreq(FFT_SIZE, 1.0 / rate)
            fmin, fmax = 40.0, min(16000.0, rate / 2.0 - 1.0)
            edges = np.geomspace(fmin, max(fmax, fmin * 2), BANDS + 1)
            for i in range(BANDS):
                mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
                if np.any(mask):
                    bands[i] = float(np.max(mag[mask]))
                else:
                    idx = int(np.argmin(np.abs(freqs - np.sqrt(edges[i] * edges[i + 1]))))
                    bands[i] = float(mag[idx])
            # dB scale: -70 dB .. 0 dB -> 0..1, gentle tilt so highs stay visible
            db = 20.0 * np.log10(bands + 1e-9)
            bands = np.clip((db + 70.0) / 70.0, 0.0, 1.0)
            bands *= np.linspace(1.0, 1.35, BANDS)
            bands = np.clip(bands, 0.0, 1.0).astype(np.float32)

            src = data[-min(len(data), max(int(rate * 0.04), WAVE_POINTS)):]
            idx = np.linspace(0, len(src) - 1, WAVE_POINTS)
            wave = np.interp(idx, np.arange(len(src)), src).astype(np.float32)
            gain = max(float(np.max(np.abs(wave))), 0.08)
            wave = np.clip(wave / gain, -1.0, 1.0)

        with self._lock:
            rising = bands > self._smooth
            coeff = np.where(rising, 0.6, 0.16)  # fast attack, slow release
            self._smooth = (self._smooth + (bands - self._smooth) * coeff).astype(np.float32)
            self._rms = rms
            smooth = self._smooth.copy()
        return {
            "bands": [round(float(x), 4) for x in smooth],
            "wave": [round(float(x), 4) for x in wave],
            "rms": round(float(rms), 5),
            "listening": self._listening,
            "device_id": self._device_id,
            "error": self._error,
        }

    @property
    def listening(self) -> bool:
        return self._listening

    @property
    def device_id(self) -> int | None:
        return self._device_id
