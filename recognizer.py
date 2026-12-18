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
from aiohttp_retry import ExponentialRetry
from shazamio import Shazam

CACHE_DIR = Path(__file__).resolve().parent / "cache"
UA = "DiscPlay/0.1 (personal use)"
RECOGNIZE_RATE = 16000
SHAZAM_TIMEOUT_S = 15.0  # hard cap: shazamio retries up to 20 times and can otherwise hang for minutes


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
        body, _ = _http_get("https://itunes.apple.com/search?" + q, timeout=5)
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
        "duration_s": _itunes_duration(best),
    }


def _itunes_duration(item: dict[str, Any]) -> float | None:
    try:
        ms = float(item.get("trackTimeMillis") or 0)
    except (TypeError, ValueError):
        return None
    return round(ms / 1000.0, 2) if ms > 0 else None


def _shazam_apple_id(track: dict[str, Any]) -> str | None:
    """Apple Music / iTunes track id that Shazam links to, if any."""
    hub = track.get("hub") or {}
    for action in hub.get("actions") or []:
        if action.get("type") == "applemusicplay" and action.get("id"):
            return str(action["id"])
    adamid = track.get("hub", {}).get("options") or []
    for opt in adamid:
        for action in opt.get("actions") or []:
            if action.get("type") == "applemusicplay" and action.get("id"):
                return str(action["id"])
    return None


def _itunes_lookup(track_id: str) -> dict[str, Any] | None:
    """Exact iTunes lookup by track id, so the duration is the matched recording."""
    try:
        q = urllib.parse.urlencode({"id": str(track_id)})
        body, _ = _http_get("https://itunes.apple.com/lookup?" + q, timeout=5)
        results = json.loads(body.decode("utf-8")).get("results") or []
    except Exception:
        return None
    for r in results:
        if r.get("trackTimeMillis"):
            return r
    return None


def _match_offset(result: dict[str, Any] | None) -> float | None:
    """Seconds into the song where the recognised clip starts (matches[0].offset)."""
    matches = (result or {}).get("matches") or []
    if not matches:
        return None
    try:
        return round(float((matches[0] or {}).get("offset")), 2)
    except (TypeError, ValueError):
        return None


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
    import aiohttp
    from shazamio.client import HTTPClient

    # short per-request timeout and few retries, so a stalled connection fails fast
    client = HTTPClient(retry_options=ExponentialRetry(attempts=2, max_timeout=4, statuses={500, 502, 503, 504, 429}))
    try:
        client_kwargs = {"http_client": client}
        shazam = Shazam(**client_kwargs)
    except TypeError:
        shazam = Shazam()
    try:
        return await asyncio.wait_for(shazam.recognize(wav_bytes), timeout=SHAZAM_TIMEOUT_S)
    finally:
        try:
            await asyncio.wait_for(shazam.close(), timeout=3.0)
        except Exception:
            pass
        try:
            await asyncio.wait_for(client.close(), timeout=3.0)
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
    except asyncio.TimeoutError:
        return {"ok": False, "matched": False, "error": f"Shazam timed out after {SHAZAM_TIMEOUT_S:.0f} s"}
    except Exception as exc:
        return {"ok": False, "matched": False, "error": f"Shazam request failed: {exc}"}

    track = (result or {}).get("track")
    if not track:
        return {"ok": True, "matched": False, "offset_s": None, "duration_s": None}

    info = _parse_track(track)
    info["art_source"] = "shazam" if info["artwork_url"] else ""
    info["offset_s"] = _match_offset(result)
    info["clip_len_s"] = round(len(pcm) / float(rate), 2)  # length of audio sent to Shazam
    info["duration_s"] = None
    info["duration_source"] = ""

    up = _itunes_upgrade(info["artist"], info["title"])
    # Prefer the exact Apple track Shazam links to: a text search can land on a
    # radio edit / remix with a different length.
    apple_id = _shazam_apple_id(track)
    exact = _itunes_lookup(apple_id) if apple_id else None
    if exact and _itunes_duration(exact):
        info["duration_s"] = _itunes_duration(exact)
        info["duration_source"] = "itunes-lookup"
    elif up and up.get("duration_s"):
        info["duration_s"] = up["duration_s"]
        info["duration_source"] = "itunes-search"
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
