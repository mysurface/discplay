"""Song recognition (ShazamIO) and album-art caching for DiscPlay."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Any

import numpy as np
from aiohttp_retry import ExponentialRetry
from shazamio import Shazam

def _app_dir() -> Path:
    """Folder of main.py, or of DiscPlay.exe when frozen by PyInstaller."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CACHE_DIR = _app_dir() / "cache"
UA = "DiscPlay/0.1 (personal use)"
RECOGNIZE_RATE = 16000
SHAZAM_TIMEOUT_S = 15.0  # hard cap: shazamio retries up to 20 times and can otherwise hang for minutes
AUDIOTAG_URL = "https://audiotag.info/api"
AUDIOTAG_RATE = 8000  # AudioTag's documented native rate: 8 kHz mono 16-bit WAV
AUDIOTAG_MIN_S = 12.0  # a 10 s upload comes back "audio is too short"; 12 s is accepted
AUDIOTAG_TAKE_S = 15.0  # how much of the ring a miss may send; their useful range starts here
AUDIOTAG_POLL_S = 1.0
AUDIOTAG_WAIT_S = 12.0  # give up polling so a miss still finishes inside the 30 s identify watchdog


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
        "title": best.get("trackName") or "",
        "artist": best.get("artistName") or "",
    }


def _itunes_duration(item: dict[str, Any]) -> float | None:
    try:
        ms = float(item.get("trackTimeMillis") or 0)
    except (TypeError, ValueError):
        return None
    return round(ms / 1000.0, 2) if ms > 0 else None


def _isrc_storefront(track: dict[str, Any]) -> str | None:
    """Apple storefront from this recording's ISRC, or None when it has none.

    The first two letters are the registrant country (JP, HK, US, BR, ...).
    Nothing here picks a country for every album. UK is the old ISRC spelling of GB.
    """
    isrc = track.get("isrc")
    if not isrc:
        for section in track.get("sections") or []:
            for meta in section.get("metadata") or []:
                if str(meta.get("title") or "").strip().lower() == "isrc":
                    isrc = meta.get("text")
                    break
            if isrc:
                break
    letters = re.sub(r"[^A-Za-z]", "", str(isrc or "")).upper()
    if len(letters) < 2:
        return None
    code = "GB" if letters[:2] == "UK" else letters[:2]
    # QM and QZ are US registrant prefixes, not storefronts.
    if code in {"QM", "QZ"}:
        return None
    return code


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


def _itunes_lookup(track_id: str, country: str | None = None) -> dict[str, Any] | None:
    """Exact iTunes lookup by track id, so the duration is the matched recording.

    `country` selects the storefront. The same id answers with that store's title
    and artist. No country is the US store.
    """
    params: dict[str, str] = {"id": str(track_id)}
    if country:
        params["country"] = country
    try:
        q = urllib.parse.urlencode(params)
        body, _ = _http_get("https://itunes.apple.com/lookup?" + q, timeout=5)
        results = json.loads(body.decode("utf-8")).get("results") or []
    except Exception:
        return None
    for r in results:
        if r.get("trackTimeMillis") or r.get("trackName"):
            return r
    return None


def _apply_apple_names(info: dict[str, Any], item: dict[str, Any] | None, source: str) -> bool:
    """Copy Apple's trackName and artistName onto the result. Shazam names stay if Apple has neither."""
    if not item:
        return False
    title = str(item.get("trackName") or item.get("title") or "").strip()
    artist = str(item.get("artistName") or item.get("artist") or "").strip()
    if not title and not artist:
        return False
    if title:
        info["title"] = title
    if artist:
        info["artist"] = artist
    info["name_source"] = source
    return True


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


def _dev_var(name: str) -> str:
    """Read one secret from the environment, then from the gitignored .dev.var file."""
    env = os.environ.get(name, "").strip()
    if env:
        return env
    path = _app_dir() / ".dev.var"
    if not path.is_file():
        return ""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    return ""


def _http_post(body: bytes, content_type: str, timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(
        AUDIOTAG_URL, data=body, headers={"User-Agent": UA, "Content-Type": content_type}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _form_post(fields: dict[str, str], timeout: float) -> dict[str, Any]:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    return _http_post(body, "application/x-www-form-urlencoded", timeout)


def _multipart_wav(fields: dict[str, str], wav: bytes) -> tuple[bytes, str]:
    boundary = "DiscPlay" + hashlib.sha1(wav[:128] or b"x").hexdigest()[:16]
    crlf = b"\r\n"
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            b"--" + boundary.encode() + crlf
            + f'Content-Disposition: form-data; name="{key}"'.encode() + crlf + crlf
            + value.encode() + crlf
        )
    chunks.append(
        b"--" + boundary.encode() + crlf
        + b'Content-Disposition: form-data; name="file"; filename="clip.wav"' + crlf
        + b"Content-Type: audio/wav" + crlf + crlf
        + wav + crlf
    )
    chunks.append(b"--" + boundary.encode() + b"--" + crlf)
    return b"".join(chunks), "multipart/form-data; boundary=" + boundary


def _audiotag_best(payload: dict[str, Any]) -> dict[str, str] | None:
    """Highest-confidence candidate. Each track row is [title, artist, album, year]."""
    best_row = None
    best_score = -1.0
    for item in payload.get("data") or []:
        tracks = item.get("tracks") or []
        if not tracks or not isinstance(tracks[0], (list, tuple)) or len(tracks[0]) < 2:
            continue
        try:
            score = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            score = 0.0
        if score < best_score:
            continue
        best_score = score
        best_row = tracks[0]
    if best_row is None:
        return None
    title = str(best_row[0] or "").strip()
    artist = str(best_row[1] or "").strip()
    if not title and not artist:
        return None
    album = str(best_row[2] or "").strip() if len(best_row) > 2 else ""
    year = str(best_row[3] or "").strip() if len(best_row) > 3 else ""
    return {"title": title, "artist": artist, "album": album, "year": year}


def _from_audiotag(row: dict[str, str], pcm: np.ndarray, rate: int) -> dict[str, Any]:
    info: dict[str, Any] = {
        "title": row["title"],
        "artist": row["artist"],
        "album": row["album"],
        "year": row["year"],
        "genre": "",
        "artwork_url": "",
        "shazam_url": "",
        "key": "audiotag:" + _norm(row["artist"]) + ":" + _norm(row["title"]),
        "art_source": "",
        "offset_s": None,
        "clip_len_s": round(len(pcm) / float(rate), 2),
        "duration_s": None,
        "duration_source": "",
        "name_source": "audiotag",
        "match_source": "audiotag",
    }
    up = _itunes_upgrade(info["artist"], info["title"])
    if up and up.get("duration_s"):
        info["duration_s"] = up["duration_s"]
        info["duration_source"] = "itunes-search"
    if up:
        if up["artwork_url"]:
            info["artwork_url"] = up["artwork_url"]
            info["art_source"] = "itunes-600"
        info["album"] = info["album"] or up["album"]
        info["year"] = info["year"] or up["year"]
        info["genre"] = info["genre"] or up["genre"]
        _apply_apple_names(info, up, "itunes-search")
    info["artwork"] = _cache_art(info["artwork_url"])
    info.update({"ok": True, "matched": True})
    return info


def _audiotag_try(pcm: np.ndarray, rate: int) -> tuple[dict[str, Any] | None, str]:
    """Ask AudioTag about this clip. Returns (match, status). Status is '' when there is a match."""
    key = _dev_var("AUDIOTAG_API_KEY")
    if not key:
        return None, "no key"
    take = int(rate * AUDIOTAG_TAKE_S)
    if len(pcm) > take:
        pcm = pcm[-take:]
    seconds = len(pcm) / float(rate) if rate else 0.0
    # Their server rejects a 10 s file. Never upload until this clip is long enough.
    if seconds < AUDIOTAG_MIN_S:
        return None, f"under {AUDIOTAG_MIN_S:.0f}s"
    wav = pcm_to_wav_bytes(resample(pcm, rate, AUDIOTAG_RATE), AUDIOTAG_RATE)
    fields = {
        "apikey": key,
        "action": "identify",
        "start_time": "0",
        "time_len": str(int(seconds)),
    }
    try:
        body, ctype = _multipart_wav(fields, wav)
        started = _http_post(body, ctype, timeout=20)
    except Exception as exc:
        return None, f"request failed: {exc}"
    if not started.get("success"):
        return None, str(started.get("error") or "identify rejected")
    token = str(started.get("token") or "")
    if not token:
        return None, "no token"
    deadline = time.monotonic() + AUDIOTAG_WAIT_S
    payload: dict[str, Any] = {}
    while True:
        try:
            payload = _form_post({"apikey": key, "action": "get_result", "token": token}, timeout=15)
        except Exception as exc:
            return None, f"result failed: {exc}"
        if not payload.get("success"):
            return None, str(payload.get("error") or "result rejected")
        state = str(payload.get("result") or "")
        if state == "found":
            row = _audiotag_best(payload)
            if not row:
                return None, "found with no track"
            return _from_audiotag(row, pcm, rate), ""
        if state == "not found":
            return None, "not found"
        if state != "wait" or time.monotonic() >= deadline:
            return None, state or "still waiting"
        time.sleep(AUDIOTAG_POLL_S)


def _audiotag_or(pcm: np.ndarray, rate: int, miss: dict[str, Any]) -> dict[str, Any]:
    """On a Shazam miss or request failure, try AudioTag with the clip it was given."""
    found, status = _audiotag_try(pcm, rate)
    if found:
        return found
    if status:
        miss["audiotag"] = status
    return miss


def identify(pcm: np.ndarray, rate: int, seconds: float = 10.0) -> dict[str, Any]:
    """Identify the latest audio. Always returns a dict; never raises."""
    if len(pcm) == 0:
        return {"ok": False, "matched": False, "error": "No audio captured yet."}
    # `pcm` may be longer than the Shazam clip. Shazam hears the tail. AudioTag, only
    # after Shazam fails, hears the whole buffer because it rejects a 10 s upload.
    need = int(rate * seconds)
    shazam_pcm = pcm[-need:] if len(pcm) > need else pcm
    if len(shazam_pcm) < rate * 3:
        return {"ok": False, "matched": False, "error": "Need at least 3 seconds of audio."}
    wav = pcm_to_wav_bytes(resample(shazam_pcm, rate), RECOGNIZE_RATE)
    try:
        result = asyncio.run(_recognize_async(wav))
    except asyncio.TimeoutError:
        return _audiotag_or(
            pcm, rate,
            {"ok": False, "matched": False, "error": f"Shazam timed out after {SHAZAM_TIMEOUT_S:.0f} s"},
        )
    except Exception as exc:
        return _audiotag_or(
            pcm, rate,
            {"ok": False, "matched": False, "error": f"Shazam request failed: {exc}"},
        )

    track = (result or {}).get("track")
    if not track:
        return _audiotag_or(pcm, rate, {"ok": True, "matched": False, "offset_s": None, "duration_s": None})

    info = _parse_track(track)
    info["art_source"] = "shazam" if info["artwork_url"] else ""
    info["offset_s"] = _match_offset(result)
    info["clip_len_s"] = round(len(shazam_pcm) / float(rate), 2)  # length of audio sent to Shazam
    info["duration_s"] = None
    info["duration_source"] = ""
    info["name_source"] = "shazam"
    info["match_source"] = "shazam"
    shazam_artist, shazam_title = info["artist"], info["title"]

    up = _itunes_upgrade(shazam_artist, shazam_title)
    # Prefer the exact Apple track Shazam links to: a text search can land on a
    # radio edit / remix with a different length. The storefront comes from the
    # recording's ISRC, so a Japanese release is read in JP and a Hong Kong one in HK.
    apple_id = _shazam_apple_id(track)
    store = _isrc_storefront(track)
    record = _itunes_lookup(apple_id, store) if apple_id and store else None
    name_source = f"itunes-{store.lower()}" if record else ""
    if apple_id and record is None:
        record = _itunes_lookup(apple_id)
        name_source = "itunes" if record else ""
    if record and _itunes_duration(record):
        info["duration_s"] = _itunes_duration(record)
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

    if not _apply_apple_names(info, record, name_source or "itunes"):
        _apply_apple_names(info, up, "itunes-search")

    info["artwork"] = _cache_art(info["artwork_url"])
    if not info["artwork"] and info["art_source"] == "itunes-600":
        # fall back to Shazam's own cover if the iTunes download failed
        shazam_art = _parse_track(track)["artwork_url"]
        info["artwork"] = _cache_art(shazam_art)
        info["art_source"] = "shazam" if info["artwork"] else ""
    info.update({"ok": True, "matched": True})
    return info
