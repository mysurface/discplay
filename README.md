# DiscPlay

Frameless Windows desktop "now playing" display: listens to an input device, identifies the song with ShazamIO, downloads album art, and draws a live audio visualizer. Personal use. Base version (UI is a placeholder until the nostalgic art direction lands).

## Launch

```powershell
cd C:\Users\User\Documents\PythonProject\discplay
.\.venv\Scripts\python.exe main.py        # with console (shows errors)
.\.venv\Scripts\pythonw.exe main.py       # no console window
```

Debug (right-click > Inspect in the window): `.\.venv\Scripts\python.exe main.py --debug`

## Use

- Pick an input device (default marked `*`). A microphone hears the room; **Stereo Mix (Realtek)** hears what the PC itself plays.
- **Listen** starts capture. **Identify Now** (or Space) recognizes the last ~10 s.
- **Auto** (on by default) identifies every ~25 s while listening, but only when the sound is above a quiet threshold, so silence never triggers Shazam.
- Drag the title bar to move the window. `–` minimize, `□` / F11 fullscreen, `✕` close.

## Files

- `main.py` - pywebview frameless window and JS API (`get_devices`, `start_listening`, `stop_listening`, `identify_now`, `set_auto_identify`, `get_state`, `get_spectrum`, `minimize_window`, `toggle_fullscreen`, `close_window`).
- `audio.py` - sounddevice capture into a 10 s ring buffer, 32-band smoothed spectrum, waveform, RMS.
- `recognizer.py` - WAV encoding, ShazamIO recognition, iTunes Search 600x600 art upgrade, art cached in `cache/` and returned as a base64 data URL.
- `ui/` - `index.html`, `styles.css` (theme variables at the top), `app.js` (canvas visualizer).

## Setup (already done)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Notes

- ShazamIO uses Shazam's unofficial API; it can rate-limit or change. Keep auto-identify at ~25 s.
- Later packaging: PyInstaller `--onedir`.
