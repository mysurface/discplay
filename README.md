# DiscPlay

Version 0.6.0 (`VERSION`). Frameless Windows "now playing" display: listens to an input device, identifies the song with Shazam, takes the artist and title from Apple, and draws a live audio visualizer. Personal use.

## 0.6.0

Added the **Photo Slideshow** theme (ui/themes/slideshow/), a generic declarative **Theme Settings…** engine (any theme pack can declare "settings" in its 	heme.json, saved per user in cache/theme_config/<id>.json and applied live), a fast token-scoped local photo server (local_media.py with EXIF orientation & HEIC support, skipping videos/sidecars), and **Set Album (Manual)…** in the tray (lbum_lookup.py + manual_album_dialog.py) to look up and lock album cover/artist/year via Discogs (DISCOGS_TOKEN in .dev.var), MusicBrainz, or iTunes while keeping live audio visuals running. Both WinForms tray dialogs use native Windows 11 dark title bars and 150% DPI-aware layouts.

## 0.5.0

Added the Sound Burger (yellow) and Flip Clock (Midnight Olive) themes, a tray Recent Tracks copy submenu (last 10) backed by `cache/history.json` plus an append-only `cache/play_history.log`, and suppressed raw backend error text from appearing on any visualization screen (errors remain in `cache/discplay.log`).

## 0.4.0

MiniDisc Bento (dark slate theme with CRT monitor, live dot-matrix EQ, phosphor oscilloscope, and cached History playlist) replaces the original Hi-Fi theme. The themes, in picker and tray order, are 1. MiniDisc Bento (default) and 2. Broadway Big Display. A saved Hi-Fi choice falls back to MiniDisc Bento.

## 0.3.0

Themes are packs. Broadway and Hi-Fi each have their own page, stylesheet, and script in `ui/themes/<id>/`. The player loads that script only while the pack is the active theme, and the tray lists a theme only when its folder is installed. The two current themes look the same as in 0.2.0: Broadway is the street billboard with the auto-hiding bar, and Hi-Fi is the original layout.


## 0.2.0

Shazam identifies the recording. The on-screen artist and title come from Apple, using the recording's own ISRC storefront. A Shazam miss is sent to AudioTag once 15 seconds of that song are in the buffer.

The default launch docks the window behind the desktop icons and keeps the controls on a taskbar tray icon.

## Launch

```powershell
cd C:\Users\User\Documents\PythonProject\discplay
.\.venv\Scripts\python.exe main.py        # desktop background, with console
.\.venv\Scripts\pythonw.exe main.py       # same, no console window
.\.venv\Scripts\python.exe main.py --window   # normal frameless 1280x720 window
```

Debug (right-click > Inspect in the window): `.\.venv\Scripts\python.exe main.py --debug`

## Use

- The tray icon sits on the taskbar. Click it for Listen, Identify Now, Auto-Identify, input device, theme (MiniDisc Bento, Broadway Big Display, Flip Clock, Sound Burger, or Photo Slideshow), Theme Settings (when the active theme defines settings), Set Album (Manual), Recent Tracks, Window Mode, and Exit.
- Pick an input device (default marked `*`). A microphone hears the room. **Stereo Mix (Realtek)** hears what the PC itself plays.
- Listening starts on launch in desktop mode. **Auto-Identify** is on by default. It identifies when a track starts, from the gap between songs or from the recognised duration, and retries a miss a few times.
- Shazam hears the clip. Apple does not. After a match, the artist and title come from the free iTunes lookup. The storefront is the recording's own ISRC country, so a Japanese, Hong Kong, US, UK, or Brazilian release keeps that catalog's script. Nothing picks one country for every album.
- A Shazam miss is sent to AudioTag once 15 seconds of the current song are in the buffer. AudioTag rejects anything under 12 seconds, so a short first shot waits instead of uploading. The key is `AUDIOTAG_API_KEY` in `.dev.var`, which is not committed.
- In Window Mode, drag the title bar to move the window. `–` minimize, `□` / F11 fullscreen, `✕` close.

## Files

- `main.py` - pywebview frameless window and JS API (`get_devices`, `start_listening`, `stop_listening`, `identify_now`, `set_auto_identify`, `get_state`, `get_spectrum`, `list_themes`, `read_theme_script`, `set_theme`, `minimize_window`, `toggle_fullscreen`, `close_window`).
- `audio.py` - sounddevice capture into a 20 s ring buffer, 32-band smoothed spectrum, waveform, RMS. Shazam uses the last 6–10 s. AudioTag uses the last 15 s.
- `recognizer.py` - WAV encoding, ShazamIO recognition, iTunes names and 600x600 art, AudioTag fallback. Art is cached in `cache/` and returned as a base64 data URL.
- `album_lookup.py` & `manual_album_dialog.py` - manual album search (Discogs / MusicBrainz / iTunes) and native WinForms picker dialog.
- `theme_settings_dialog.py` & `local_media.py` - generic WinForms Theme Settings dialog driven by each theme's `theme.json` schema, plus a scoped read-only localhost image server (JPG/PNG/WebP/HEIC, EXIF-oriented, ignoring videos/sidecars).
- `ui/` - the host page (`index.html`, `styles.css`, `app.js`). It draws the title bar and the Listen controls, polls playback, and loads one theme pack.
- `ui/themes/<id>/` - a theme pack: `theme.json`, `theme.css`, `theme.js`. The tray lists a pack only when that folder is installed, and its script runs only while it is the active theme. `bento` is MiniDisc Bento (default), `broadway` is Broadway Big Display, `flipclock` is Flip Clock, `soundburger` is Sound Burger, and `slideshow` is Photo Slideshow. The order is set by `THEME_ORDER` in `main.py`. Add a pack by adding another folder; the host has no copy of it.

## Setup (already done)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Notes

- ShazamIO uses Shazam's unofficial API; it can rate-limit or change. Auto-identify follows the track, not a fixed timer.
- AudioTag's free allowance is 3 hours of audio a month. It does not charge unless you buy credit yourself. A miss still stops after the retries, even when both services return nothing.
- Later packaging: PyInstaller `--onedir`.
