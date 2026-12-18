"""Song recognition (ShazamIO) and album-art caching for DiscPlay."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import re
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Any

import numpy as np
from shazamio import Shazam

CACHE_DIR = Path(__file__).resolve().parent / "cache"
UA = "DiscPlay/0.1 (personal use)"
RECOGNIZE_RATE = 16000


def resample(pcm: np.ndarray, src_rate: int, dst_rate: int = RECOGNIZE_RATE) -> np.ndarray:
    if src_rate == dst_rate or len(pcm) == 0:
        return pcm.astype(np.float32)
    n_out = int(round(len(pcm) * dst_rate / src_rate))
    x_old = np.linspace(0.0, 1.0, len(pcm), endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    return np.interp(x_new, x_old, pcm).astype(np.float32)


def pcm_to_wav_bytes(pcm: np.ndarray, rate: int) -> bytes:
    pcm16 = (np.clip(np.asarray(pcm, dtype=np.float32), -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(rate))
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def _http_get(url: str, timeout: float = 10.0) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(), resp.headers.get("Content-Type", "")


def _norm(s: str) -> str:
    return re.sub(r"[^\w]+", "", (s or "").lower())


def _parse_track(track: dict[str, Any]) -> dict[str, Any]:
    album = year = None
    for section in track.get("sections") or []:
        if section.get("type") == "SONG":
            for meta in section.get("metadata") or []:
                title = (meta.get("title") or "").lower()
                if title == "album":
                    album = meta.get("text")
                elif title == "released":
                    year = meta.get("text")
    images = track.get("images") or {}
    return {
        "title": track.get("title") or "",
        "artist": track.get("subtitle") or "",
        "album": album or "",
        "year": year or "",
        "genre": (track.get("genres") or {}).get("primary") or "",
        "artwork_url": images.get("coverarthq") or images.get("coverart") or "",
        "shazam_url": track.get("url") or "",
        "key": track.get("key") or "",
    }


def _itunes_upgrade(artist: str, title: str) -> dict[str, Any] | None:
    """Look up the track on Apple's free iTunes Search API for 600x600 art."""
    q = urllib.parse.urlencode({"term": f"{artist} {title}", "entity": "song", "media": "music", "limit": 5})
    try:
        body, _ = _http_get("https://itunes.apple.com/search?" + q, timeout=8)
        results = json.loads(body.decode("utf-8")).get("results") or []
    except Exception:
        return None
    if not results:
        return None
    want_t, want_a = _norm(title), _norm(artist)
    best = None
    for r in results:
        rt, ra = _norm(r.get("trackName", "")), _norm(r.get("artistName", ""))
        if want_t and (want_t in rt or rt in want_t) and (not want_a or want_a in ra or ra in want_a):
            best = r
            break
    best = best or results[0]
    art = best.get("artworkUrl100") or ""
    art = re.sub(r"/\d+x\d+bb", "/600x600bb", art)
    return {
        "artwork_url": art,
        "album": best.get("collectionName") or "",
        "year": (best.get("releaseDate") or "")[:4],
        "genre": best.get("primaryGenreName") or "",
    }


def _cache_art(url: str) -> str:
    """Download art into cache/ and return a base64 data URL ('' on failure)."""
    if not url:
        return ""
    CACHE_DIR.mkdir(exist_ok=True)
    ext = ".png" if url.lower().split("?")[0].endswith(".png") else ".jpg"
    path = CACHE_DIR / (hashlib.sha1(url.encode("utf-8")).hexdigest()[:20] + ext)
    try:
        if path.exists() and path.stat().st_size > 0:
            data = path.read_bytes()
            ctype = "image/png" if ext == ".png" else "image/jpeg"
        else:
            data, ctype = _http_get(url, timeout=10)
            if not data:
                return ""
            if not ctype.startswith("image/"):
                ctype = "image/png" if ext == ".png" else "image/jpeg"
            path.write_bytes(data)
        return f"data:{ctype.split(';')[0]};base64," + base64.b64encode(data).decode("ascii")
    except Exception:
        return ""


async def _recognize_async(wav_bytes: bytes) -> dict[str, Any]:
    shazam = Shazam()
    try:
        return await shazam.recognize(wav_bytes)
    finally:
        try:
            await shazam.close()
        except Exception:
            pass


def identify(pcm: np.ndarray, rate: int, seconds: float = 10.0) -> dict[str, Any]:
    """Identify the latest audio. Always returns a dict; never raises."""
    if len(pcm) == 0:
        return {"ok": False, "matched": False, "error": "No audio captured yet."}
    need = int(rate * seconds)
    pcm = pcm[-need:]
    if len(pcm) < rate * 3:
        return {"ok": False, "matched": False, "error": "Need at least 3 seconds of audio."}
    wav = pcm_to_wav_bytes(resample(pcm, rate), RECOGNIZE_RATE)
    try:
        result = asyncio.run(_recognize_async(wav))
    except Exception as exc:
        return {"ok": False, "matched": False, "error": f"Shazam request failed: {exc}"}

    track = (result or {}).get("track")
    if not track:
        return {"ok": True, "matched": False}

    info = _parse_track(track)
    info["art_source"] = "shazam" if info["artwork_url"] else ""

    up = _itunes_upgrade(info["artist"], info["title"])
    if up:
        if up["artwork_url"]:
            info["artwork_url"] = up["artwork_url"]
            info["art_source"] = "itunes-600"
        info["album"] = info["album"] or up["album"]
        info["year"] = info["year"] or up["year"]
        info["genre"] = info["genre"] or up["genre"]

    info["artwork"] = _cache_art(info["artwork_url"])
    if not info["artwork"] and info["art_source"] == "itunes-600":
        # fall back to Shazam's own cover if the iTunes download failed
        shazam_art = _parse_track(track)["artwork_url"]
        info["artwork"] = _cache_art(shazam_art)
        info["art_source"] = "shazam" if info["artwork"] else ""
    info.update({"ok": True, "matched": True})
    return info
