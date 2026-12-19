# DiscPlay

Version 0.2.0 (`VERSION`). Frameless Windows "now playing" display: listens to an input device, identifies the song with Shazam, takes the artist and title from Apple, and draws a live audio visualizer. Personal use.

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

- The tray icon sits on the taskbar. Click it for Listen, Identify Now, Auto-Identify, input device, theme, Window Mode, and Exit.
- Pick an input device (default marked `*`). A microphone hears the room. **Stereo Mix (Realtek)** hears what the PC itself plays.
- Listening starts on launch in desktop mode. **Auto-Identify** is on by default. It identifies when a track starts, from the gap between songs or from the recognised duration, and retries a miss a few times.
- Shazam hears the clip. Apple does not. After a match, the artist and title come from the free iTunes lookup. The storefront is the recording's own ISRC country, so a Japanese, Hong Kong, US, UK, or Brazilian release keeps that catalog's script. Nothing picks one country for every album.
- A Shazam miss is sent to AudioTag once 15 seconds of the current song are in the buffer. AudioTag rejects anything under 12 seconds, so a short first shot waits instead of uploading. The key is `AUDIOTAG_API_KEY` in `.dev.var`, which is not committed.
- In Window Mode, drag the title bar to move the window. `–` minimize, `□` / F11 fullscreen, `✕` close.

## Files

- `main.py` - pywebview frameless window and JS API (`get_devices`, `start_listening`, `stop_listening`, `identify_now`, `set_auto_identify`, `get_state`, `get_spectrum`, `minimize_window`, `toggle_fullscreen`, `close_window`).
- `audio.py` - sounddevice capture into a 20 s ring buffer, 32-band smoothed spectrum, waveform, RMS. Shazam uses the last 6–10 s. AudioTag uses the last 15 s.
- `recognizer.py` - WAV encoding, ShazamIO recognition, iTunes names and 600x600 art, AudioTag fallback. Art is cached in `cache/` and returned as a base64 data URL.
- `ui/` - `index.html`, `styles.css` (theme variables at the top), `app.js` (canvas visualizer).

## Setup (already done)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Notes

- ShazamIO uses Shazam's unofficial API; it can rate-limit or change. Auto-identify follows the track, not a fixed timer.
- AudioTag's free allowance is 3 hours of audio a month. It does not charge unless you buy credit yourself. A miss still stops after the retries, even when both services return nothing.
- Later packaging: PyInstaller `--onedir`.
