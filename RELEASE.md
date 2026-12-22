# DiscPlay Release Notes

## 1.0.0

First standalone Windows release.

- **Last-state persistence:** DiscPlay saves your active theme, input device, and Auto-Identify setting in `cache/app_state.json` and restores them automatically on the next launch (falling back cleanly to defaults if a theme folder is removed or a device is unplugged).
- **Standalone `.exe` support:** When running as `DiscPlay.exe` (PyInstaller `--onedir`), `ui/`, `cache/`, and an optional `.dev.var` resolve directly beside `DiscPlay.exe`, so new theme packs can be dropped into `ui/themes/` without rebuilding. Single-instance checks and Windows 11 tray-icon promotion also recognize `DiscPlay.exe`.
- **Release script (`build_release.ps1`):** Reads `VERSION`, builds `DiscPlay.exe` with `assets/discplay.ico`, bundles `ui/`, `VERSION`, and `README.md` into `release\discplay_v<VERSION>.zip`, and verifies no personal `cache/` or `.dev.var` files are included.

## 0.6.0

- Added the **Photo Slideshow** theme (`ui/themes/slideshow/`): full-screen photo hero, blurred ambient framing for portrait photos, 6 transitions (`Pull back`, `Ken Burns`, `Fade`, `Cut`, `Drift`, `Random`), orientation filter (`Both`, `Landscape`, `Portrait`), and 3 minimal bottom-right music overlays (`Corner Whisper Pill`, `Gallery Caption`, `Auto-Peek`).
- Added a generic declarative **Theme Settings…** engine (`theme_settings_dialog.py`): any theme pack can declare `"settings"` in its `theme.json`, saved per user in `cache/theme_config/<id>.json` and applied live with no restart.
- Added a fast, token-scoped local photo server (`local_media.py`) supporting JPG, PNG, WebP, BMP, GIF, and iPhone HEIC/HEIF with automatic EXIF orientation correction while skipping videos and sidecars.
- Added **Set Album (Manual)…** in the tray (`album_lookup.py` + `manual_album_dialog.py`) to look up and lock album cover art, artist, and year via Discogs (`DISCOGS_TOKEN`), MusicBrainz, or iTunes while keeping live audio visuals running.
- Upgraded both WinForms tray dialogs with native Windows 11 dark title bars and 150% DPI-aware layouts.

## 0.5.0

- Added the **Sound Burger** (yellow) and **Flip Clock** (Midnight Olive) themes.
- Added a tray **Recent Tracks** copy submenu (last 10) backed by `cache/history.json` plus an append-only `cache/play_history.log`.
- Suppressed raw backend error text from appearing on any visualization screen (errors remain in `cache/discplay.log`).

## 0.4.0

- Added **MiniDisc Bento** (dark slate theme with CRT monitor, live dot-matrix EQ, phosphor oscilloscope, and cached History playlist), replacing the original Hi-Fi theme as the default.

## 0.3.0

- Converted themes into self-contained packs under `ui/themes/<id>/` (`theme.json`, `theme.css`, `theme.js`), loaded only while active and listed in the tray only when installed.

## 0.2.0

- Added Shazam audio recognition with Apple iTunes metadata/art lookup using the recording's ISRC storefront, plus AudioTag fallback on Shazam misses.
- Docked the default launch behind Windows desktop icons with controls in the taskbar tray.
