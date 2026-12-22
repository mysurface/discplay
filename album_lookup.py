"""Manual album lookup for DiscPlay (tray "Set Album (Manual)...").

One text box accepts three kinds of input:
  * a Discogs release URL or numeric release ID  -> Discogs /releases/<id>
  * a catalog number such as VICL-423            -> Discogs search by catno (token) + MusicBrainz catno
  * artist + album text                          -> Discogs search (token) + iTunes album search
                                                    + MusicBrainz release search

Discogs has required authentication for every API request since 1 Dec 2026, so Discogs is
only queried when a free personal access token is available (DISCOGS_TOKEN in the
environment, or in the gitignored .dev.var / .env file next to main.py). Without a token
the lookup still works through MusicBrainz + Cover Art Archive and Apple iTunes Search.

Every function returns data and never raises; problems are written to cache/discplay.log.
"""
from __future__ import annotations

import json
import os
import sys
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

def _app_dir() -> Path:
    """Folder of main.py, or of DiscPlay.exe when frozen by PyInstaller."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE_DIR = _app_dir()
LOG_FILE = BASE_DIR / "cache" / "discplay.log"
UA = "DiscPlay/0.5 (personal use)"
MAX_RESULTS = 6
HTTP_TIMEOUT_S = 10.0

_mb_lock = threading.Lock()
_mb_last = [0.0]


def log(msg: str) -> None:
    try:
        LOG_FILE.parent.mkdir(exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- secrets
def _secret(name: str) -> str:
    """Environment first, then the gitignored .dev.var and .env files. Never logged."""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    for fname in (".dev.var", ".env"):
        path = BASE_DIR / fname
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() == name:
                value = value.strip().strip('"').strip("'")
                if value:
                    return value
    return ""


def discogs_token() -> str:
    return _secret("DISCOGS_TOKEN")


# ---------------------------------------------------------------- http
def _get(url: str, headers: dict[str, str] | None = None, timeout: float = HTTP_TIMEOUT_S,
         retries: int = 0) -> tuple[bytes | None, str]:
    """GET returning (body, error). Retries MusicBrainz-style 503 'busy' responses."""
    hdrs = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    last = ""
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(), ""
        except urllib.error.HTTPError as exc:
            last = f"HTTP {exc.code}"
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(1.2 * (attempt + 1))
                continue
            return None, last
        except Exception as exc:  # URLError, timeout, ssl
            last = f"{type(exc).__name__}: {exc}"
            if attempt < retries:
                time.sleep(1.0)
                continue
            return None, last
    return None, last or "request failed"


def _get_json(url: str, headers: dict[str, str] | None = None, retries: int = 0) -> tuple[Any, str]:
    body, err = _get(url, headers, retries=retries)
    if body is None:
        return None, err
    try:
        return json.loads(body.decode("utf-8")), ""
    except Exception as exc:
        return None, f"bad JSON: {exc}"


def _mb_json(url: str) -> tuple[Any, str]:
    """MusicBrainz asks for at most one request per second."""
    with _mb_lock:
        wait = 1.1 - (time.monotonic() - _mb_last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            return _get_json(url, retries=3)
        finally:
            _mb_last[0] = time.monotonic()


def _norm(s: Any) -> str:
    return re.sub(r"[\W_]+", "", str(s or "").lower())


def _year(v: Any) -> str:
    m = re.search(r"\d{4}", str(v or ""))
    return m.group(0) if m and m.group(0) != "0000" else ""


# ---------------------------------------------------------------- input classification
_DISCOGS_URL = re.compile(r"discogs\.com/(?:[a-z]{2}(?:[-_][a-z]{2})?/)?release/(\d+)", re.I)
_CATNO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-/ ]{1,22}$")


def classify(query: str) -> tuple[str, str]:
    """Return (kind, value): kind is 'discogs_id', 'catno' or 'text'."""
    q = " ".join(str(query or "").split())
    m = _DISCOGS_URL.search(q)
    if m:
        return "discogs_id", m.group(1)
    m = re.fullmatch(r"(?:discogs\s*[:#]?\s*|r)?\[?r?(\d{2,})\]?", q, re.I)
    if m:
        return "discogs_id", m.group(1)
    # catalog numbers: one token (or "VICL 423"), letters and digits, usually a hyphen
    if " - " not in f" {q} " and _CATNO.match(q) and re.search(r"\d", q):
        tokens = q.split(" ")
        if len(tokens) == 1 or (len(tokens) == 2 and tokens[0].isalpha() and tokens[1].isdigit()):
            if "-" in q or (len(tokens) == 1 and re.search(r"[A-Za-z]", q)) or len(tokens) == 2:
                return "catno", q
    return "text", q


# ---------------------------------------------------------------- candidate helpers
def _label(c: dict[str, Any]) -> str:
    bits = [b for b in (c.get("year"), c.get("catno"), c.get("format"), c.get("source_label")) if b]
    head = " — ".join(b for b in (c.get("artist"), c.get("album")) if b) or "(untitled)"
    return f"{head} ({' · '.join(bits)})" if bits else head


def _candidate(source: str, rid: Any, artist: str, album: str, year: str = "", catno: str = "",
               fmt: str = "", artwork_url: str = "", **extra: Any) -> dict[str, Any]:
    c = {
        "id": str(rid),
        "source": source,
        "artist": str(artist or "").strip(),
        "album": str(album or "").strip(),
        "year": _year(year),
        "catno": str(catno or "").strip(),
        "format": str(fmt or "").strip(),
        "artwork_url": artwork_url or "",
        "source_label": {"discogs": "Discogs", "musicbrainz": "MusicBrainz", "itunes": "iTunes"}.get(source, source),
    }
    c.update(extra)
    c["label"] = _label(c)
    return c


# ---------------------------------------------------------------- Discogs
def _discogs_headers() -> dict[str, str] | None:
    tok = discogs_token()
    return {"Authorization": f"Discogs token={tok}"} if tok else None


def _discogs_release_candidate(rid: str) -> tuple[dict[str, Any] | None, str]:
    hdrs = _discogs_headers()
    if not hdrs:
        return None, "no Discogs token"
    data, err = _get_json(f"https://api.discogs.com/releases/{rid}", hdrs)
    if data is None:
        log(f"manual lookup discogs release {rid} failed: {err}")
        return None, err
    return _discogs_from_release(data), ""


def _discogs_artist(artists: list[dict[str, Any]] | None) -> str:
    names = []
    for a in artists or []:
        name = re.sub(r"\s\(\d+\)$", "", str(a.get("name") or ""))
        if a.get("anv"):
            name = str(a["anv"])
        join = str(a.get("join") or "").strip()
        names.append(name + (f" {join}" if join and join != "," else ("," if join == "," else "")))
    return " ".join(n for n in names if n).strip().rstrip(",")


def _discogs_images(data: dict[str, Any]) -> str:
    imgs = data.get("images") or []
    primary = [i for i in imgs if i.get("type") == "primary"] or imgs
    if primary:
        return primary[0].get("uri") or primary[0].get("resource_url") or ""
    return ""


def _discogs_from_release(data: dict[str, Any]) -> dict[str, Any]:
    labels = data.get("labels") or []
    formats = data.get("formats") or []
    fmt = ", ".join(
        " ".join([str(f.get("name") or "")] + [str(d) for d in (f.get("descriptions") or [])]).strip()
        for f in formats
    )
    c = _candidate(
        "discogs", data.get("id"), _discogs_artist(data.get("artists")), data.get("title") or "",
        data.get("year") or data.get("released") or "", (labels[0].get("catno") if labels else "") or "",
        fmt, _discogs_images(data),
    )
    c["_release"] = data
    return c


def _discogs_search(params: dict[str, str]) -> list[dict[str, Any]]:
    hdrs = _discogs_headers()
    if not hdrs:
        return []
    q = dict(params)
    q.update({"type": "release", "per_page": str(MAX_RESULTS)})
    data, err = _get_json("https://api.discogs.com/database/search?" + urllib.parse.urlencode(q), hdrs)
    if data is None:
        log(f"manual lookup discogs search failed: {err}")
        return []
    out = []
    for r in (data.get("results") or [])[:MAX_RESULTS]:
        title = str(r.get("title") or "")
        artist, _, album = title.partition(" - ")
        if not album:
            artist, album = "", title
        fmt = ", ".join(str(x) for x in (r.get("format") or [])[:3])
        out.append(_candidate(
            "discogs", r.get("id"), artist, album, r.get("year") or "", r.get("catno") or "", fmt,
            r.get("cover_image") or "",
        ))
    return out


def _discogs_details(c: dict[str, Any]) -> dict[str, Any] | None:
    data = c.get("_release")
    if not data:
        hdrs = _discogs_headers()
        if not hdrs:
            return None
        data, err = _get_json(f"https://api.discogs.com/releases/{c['id']}", hdrs)
        if data is None:
            log(f"manual lookup discogs release {c['id']} failed: {err}")
            return None
    tracks = []
    for t in data.get("tracklist") or []:
        if str(t.get("type_") or "track") != "track":
            continue
        title = str(t.get("title") or "").strip()
        if title:
            tracks.append({"position": str(t.get("position") or len(tracks) + 1), "title": title})
    genres = [str(g) for g in (data.get("genres") or [])] + [str(s) for s in (data.get("styles") or [])]
    labels = data.get("labels") or []
    return {
        "artist": _discogs_artist(data.get("artists")) or c.get("artist", ""),
        "album": str(data.get("title") or c.get("album", "")),
        "year": _year(data.get("year") or data.get("released")) or c.get("year", ""),
        "genre": genres[0] if genres else "",
        "artwork_url": _discogs_images(data) or c.get("artwork_url", ""),
        "catno": (labels[0].get("catno") if labels else "") or c.get("catno", ""),
        "tracks": tracks,
    }


# ---------------------------------------------------------------- MusicBrainz
def _mb_artist(credit: list[Any] | None) -> str:
    parts = []
    for a in credit or []:
        if isinstance(a, dict):
            parts.append(str(a.get("name") or (a.get("artist") or {}).get("name") or ""))
            parts.append(str(a.get("joinphrase") or ""))
        elif isinstance(a, str):
            parts.append(a)
    return "".join(parts).strip()


def _mb_catno(r: dict[str, Any]) -> str:
    for li in r.get("label-info") or []:
        if li.get("catalog-number"):
            return str(li["catalog-number"])
    return ""


def _mb_format(r: dict[str, Any]) -> str:
    fmts = []
    for m in r.get("media") or []:
        f = str(m.get("format") or "")
        if f and f not in fmts:
            fmts.append(f)
    return ", ".join(fmts)


def _lucene_words(text: str) -> str:
    """Plain search words: Lucene operators/special characters removed."""
    words = re.sub(r'[+\-!(){}\[\]^"~*?:\\/&|]', " ", str(text or "")).split()
    return " ".join(w for w in words if w.upper() not in ("AND", "OR", "NOT", "TO"))


def _mb_text_search(text: str) -> list[dict[str, Any]]:
    """MusicBrainz release search for free text, best title/artist matches first."""
    words = _lucene_words(text)
    if not words:
        return []
    res = _mb_search(words) or []
    tokens = [_norm(w) for w in words.split() if _norm(w)]

    def rank(c: dict[str, Any]) -> tuple[int, int, int]:
        title = _norm(c.get("album"))
        both = title + _norm(c.get("artist"))
        title_hits = sum(1 for t in tokens if t in title)
        all_hits = sum(1 for t in tokens if t in both)
        exact = 1 if title and title in _norm(words) else 0
        return (exact, title_hits, all_hits)

    return sorted(res, key=rank, reverse=True)


def _mb_from_discogs_id(rid: str) -> list[dict[str, Any]]:
    """Without a Discogs token, find the MusicBrainz release linked to a Discogs release URL."""
    out: list[dict[str, Any]] = []
    for res in (f"https://www.discogs.com/release/{rid}", f"https://discogs.com/release/{rid}"):
        url = "https://musicbrainz.org/ws/2/url?" + urllib.parse.urlencode(
            {"resource": res, "inc": "release-rels", "fmt": "json"}
        )
        data, err = _mb_json(url)
        if data is None:
            if not str(err).startswith("HTTP 404"):
                log(f"manual lookup musicbrainz discogs-link {rid} failed: {err}")
            continue
        for rel in data.get("relations") or []:
            r = rel.get("release")
            if not r:
                continue
            out.append(_candidate(
                "musicbrainz", r.get("id"), _mb_artist(r.get("artist-credit")), r.get("title") or "",
                r.get("date") or "", _mb_catno(r), _mb_format(r), "",
                rg_id=(r.get("release-group") or {}).get("id") or "", discogs_id=rid,
            ))
        if out:
            break
    return out


def _mb_search(lucene: str) -> list[dict[str, Any]]:
    url = "https://musicbrainz.org/ws/2/release/?" + urllib.parse.urlencode(
        {"query": lucene, "fmt": "json", "limit": 12}
    )
    data, err = _mb_json(url)
    if data is None:
        log(f"manual lookup musicbrainz search failed ({lucene}): {err}")
        return None  # request failed (not the same as "no results")
    out = []
    for r in data.get("releases") or []:
        if int(r.get("score") or 0) < 60:
            continue
        c = _candidate(
            "musicbrainz", r.get("id"), _mb_artist(r.get("artist-credit")), r.get("title") or "",
            r.get("date") or "", _mb_catno(r), _mb_format(r), "",
            country=r.get("country") or "", score=int(r.get("score") or 0),
            rg_id=(r.get("release-group") or {}).get("id") or "",
        )
        out.append(c)
    return out


def _caa_front(kind: str, mbid: str) -> str:
    """Cover Art Archive front image URL if one exists ('' otherwise)."""
    if not mbid:
        return ""
    url = f"https://coverartarchive.org/{kind}/{mbid}/front-500"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA}, method="HEAD")
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            if 200 <= resp.status < 300:
                return resp.geturl() or url
    except Exception:
        pass
    return ""


def _mb_details(c: dict[str, Any]) -> dict[str, Any] | None:
    url = f"https://musicbrainz.org/ws/2/release/{c['id']}?" + urllib.parse.urlencode(
        {"inc": "recordings+artist-credits+labels+genres+release-groups", "fmt": "json"}
    )
    data, err = _mb_json(url)
    if data is None:
        log(f"manual lookup musicbrainz release {c['id']} failed: {err}")
        return None
    tracks = []
    for m in data.get("media") or []:
        for t in m.get("tracks") or []:
            title = str(t.get("title") or (t.get("recording") or {}).get("title") or "").strip()
            if title:
                tracks.append({"position": str(t.get("number") or t.get("position") or len(tracks) + 1),
                               "title": title})
    genres = sorted(data.get("genres") or [], key=lambda g: -int(g.get("count") or 0))
    rg = data.get("release-group") or {}
    if not genres:
        genres = sorted(rg.get("genres") or [], key=lambda g: -int(g.get("count") or 0))
    art = _caa_front("release", c["id"]) or _caa_front("release-group", rg.get("id") or c.get("rg_id", ""))
    artist = _mb_artist(data.get("artist-credit")) or c.get("artist", "")
    album = str(data.get("title") or c.get("album", ""))
    if not art:
        art = _itunes_album_art(artist, album)
    return {
        "artist": artist,
        "album": album,
        "year": _year(data.get("date")) or c.get("year", ""),
        "genre": str(genres[0].get("name") or "").title() if genres else "",
        "artwork_url": art,
        "catno": _mb_catno(data) or c.get("catno", ""),
        "tracks": tracks,
    }


# ---------------------------------------------------------------- iTunes
def _itunes_600(url: str) -> str:
    return re.sub(r"/\d+x\d+bb", "/600x600bb", url or "")


def _itunes_album_search(term: str, limit: int = MAX_RESULTS) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    # Default (US) store first, then JP: Japanese pressings are often only in the JP store.
    for country in (None, "JP"):
        params = {"term": term, "entity": "album", "media": "music", "limit": str(limit)}
        if country:
            params["country"] = country
        data, err = _get_json("https://itunes.apple.com/search?" + urllib.parse.urlencode(params))
        if data is None:
            log(f"manual lookup itunes search failed ({country or 'US'}): {err}")
            continue
        for r in data.get("results") or []:
            cid = str(r.get("collectionId") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            out.append(_candidate(
                "itunes", cid, r.get("artistName") or "", r.get("collectionName") or "",
                r.get("releaseDate") or "", "", "Digital", _itunes_600(r.get("artworkUrl100") or ""),
                genre=r.get("primaryGenreName") or "", country=country or "US",
            ))
    return out


def _itunes_album_art(artist: str, album: str) -> str:
    if not (artist or album):
        return ""
    want_al, want_ar = _norm(album), _norm(artist)
    for c in _itunes_album_search(f"{artist} {album}", limit=5):
        if want_al and _norm(c["album"]).startswith(want_al[: max(3, len(want_al) // 2)]):
            return c["artwork_url"]
        if want_al and want_al in _norm(c["album"]):
            return c["artwork_url"]
    return ""


def _itunes_details(c: dict[str, Any]) -> dict[str, Any] | None:
    params = {"id": c["id"], "entity": "song"}
    if c.get("country") == "JP":
        params["country"] = "JP"
    data, err = _get_json("https://itunes.apple.com/lookup?" + urllib.parse.urlencode(params))
    if data is None:
        log(f"manual lookup itunes lookup {c['id']} failed: {err}")
        return None
    album_row: dict[str, Any] = {}
    tracks = []
    for r in data.get("results") or []:
        if r.get("wrapperType") == "collection":
            album_row = r
        elif r.get("wrapperType") == "track" and r.get("kind", "song") == "song":
            tracks.append((int(r.get("discNumber") or 1), int(r.get("trackNumber") or 0),
                           str(r.get("trackName") or "")))
    tracks.sort(key=lambda t: (t[0], t[1]))
    multi = len({t[0] for t in tracks}) > 1
    tlist = [
        {"position": f"{d}-{n}" if multi else str(n or i + 1), "title": title}
        for i, (d, n, title) in enumerate(tracks) if title
    ]
    return {
        "artist": str(album_row.get("artistName") or c.get("artist", "")),
        "album": str(album_row.get("collectionName") or c.get("album", "")),
        "year": _year(album_row.get("releaseDate")) or c.get("year", ""),
        "genre": str(album_row.get("primaryGenreName") or c.get("genre", "")),
        "artwork_url": _itunes_600(album_row.get("artworkUrl100") or "") or c.get("artwork_url", ""),
        "catno": c.get("catno", ""),
        "tracks": tlist,
    }


# ---------------------------------------------------------------- public API
def _dedupe(cands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop repeats of the same pressing across sources; keep different pressings."""
    seen: set[tuple[str, str, str, str]] = set()
    out = []
    for c in cands:
        key = (_norm(c.get("artist")), _norm(c.get("album")), _norm(c.get("catno")), c.get("year", ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def search_albums(query: str) -> dict[str, Any]:
    """Search one text box for albums. Never raises.

    Returns {"ok", "kind", "direct", "results": [candidate...], "message"}.
    "direct" is True when the input was a Discogs release ID/URL that resolved, so the
    caller can load it straight away.
    """
    kind, value = classify(query)
    result: dict[str, Any] = {"ok": True, "kind": kind, "direct": False, "results": [], "message": ""}
    if not value:
        result.update(ok=False, message="Type a catalog #, Discogs URL/ID, or artist + album.")
        return result
    has_token = bool(discogs_token())
    log(f"manual lookup search kind={kind} query={value!r} discogs_token={'yes' if has_token else 'no'}")
    try:
        if kind == "discogs_id":
            if has_token:
                c, err = _discogs_release_candidate(value)
                if c is not None:
                    result.update(results=[c], direct=True)
                    return result
                log(f"manual lookup discogs release {value} failed ({err}); trying MusicBrainz link")
            linked = _mb_from_discogs_id(value)
            if linked:
                # fill artist / catno / year from the full release when MusicBrainz knows them
                result.update(results=linked[:MAX_RESULTS], direct=len(linked) == 1)
                if not has_token:
                    result["message"] = "Discogs needs a token; matched via MusicBrainz."
                return result
            if has_token:
                result.update(ok=False, message=f"Discogs release {value} not found.")
            else:
                result.update(
                    ok=False,
                    message=f"Discogs release {value}: Discogs now needs a free token (add DISCOGS_TOKEN "
                            "to .dev.var) and MusicBrainz has no link to it. Try the catalog # or artist + album.",
                )
            return result

        found: list[dict[str, Any]] = []
        if kind == "catno":
            catno = value.replace(" ", "-") if " " in value else value
            if has_token:
                found += _discogs_search({"catno": catno})
            mb = _mb_search(f'catno:"{catno}"')
            if not mb and catno != value:
                mb = _mb_search(f'catno:"{value}"')
            mb_failed = mb is None
            found += mb or []
            if not found and not mb_failed:
                # not a catalog number after all? try it as free text
                found += _itunes_album_search(value)
                found += _mb_text_search(value)
            elif not found and mb_failed:
                result.update(ok=False, message="MusicBrainz did not answer (busy or offline). Try Search again.")
        else:
            text = value.replace(" - ", " ")
            if has_token:
                found += _discogs_search({"q": text})
            found += _itunes_album_search(text)
            if not _dedupe(found):
                # fallback for albums iTunes (and Discogs) do not have, e.g. rare Japanese pressings
                found += _mb_text_search(text)
        found = _dedupe(found)[:MAX_RESULTS]
        result["results"] = found
        if not found:
            result["message"] = "No matches found"
    except Exception as exc:
        log(f"manual lookup search error: {type(exc).__name__}: {exc}")
        result.update(ok=False, message="Lookup failed (see discplay.log)")
    log(f"manual lookup search kind={kind} -> {len(result['results'])} result(s)")
    return result


def fetch_album_details(candidate: dict[str, Any]) -> dict[str, Any]:
    """Full album info for one candidate, with cover art cached like a Shazam match. Never raises."""
    src = candidate.get("source")
    details: dict[str, Any] | None = None
    try:
        if src == "discogs":
            details = _discogs_details(candidate)
        elif src == "musicbrainz":
            details = _mb_details(candidate)
        elif src == "itunes":
            details = _itunes_details(candidate)
    except Exception as exc:
        log(f"manual lookup details error ({src} {candidate.get('id')}): {type(exc).__name__}: {exc}")
        details = None
    if details is None:
        details = {
            "artist": candidate.get("artist", ""),
            "album": candidate.get("album", ""),
            "year": candidate.get("year", ""),
            "genre": candidate.get("genre", ""),
            "artwork_url": candidate.get("artwork_url", ""),
            "catno": candidate.get("catno", ""),
            "tracks": [],
        }
    artwork = ""
    try:
        from recognizer import _cache_art

        artwork = _cache_art(details.get("artwork_url") or "")
        if not artwork and src != "itunes":
            alt = _itunes_album_art(details.get("artist", ""), details.get("album", ""))
            if alt:
                details["artwork_url"] = alt
                artwork = _cache_art(alt)
    except Exception as exc:
        log(f"manual lookup art cache error: {type(exc).__name__}: {exc}")
    details["artwork"] = artwork
    details["source"] = src
    details["id"] = candidate.get("id")
    log(
        f"manual lookup loaded {src} {candidate.get('id')}: {details.get('artist')} - {details.get('album')} "
        f"({details.get('year')}) tracks={len(details.get('tracks') or [])} art={'yes' if artwork else 'no'}"
    )
    return details
