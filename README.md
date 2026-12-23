# DiscPlay

A frameless Windows desktop "now playing" display. DiscPlay listens to your Windows audio input (such as a microphone, webcam mic, or Line-In), identifies what's playing, and turns your desktop wallpaper into a live music display with swappable themes.

**[Download DiscPlay v1.0.0 for Windows](https://github.com/mysurface/discplay/releases/latest)**

![DiscPlay MiniDisc Bento theme](docs/screenshots/bento.jpg)
*MiniDisc Bento (default theme)*

| ![Broadway Big Display theme](docs/screenshots/broadway.jpg) | ![Flip Clock theme](docs/screenshots/flipclock.jpg) |
| :---: | :---: |
| **Broadway Big Display** | **Flip Clock** |
| ![Sound Burger theme](docs/screenshots/soundburger.jpg) | ![Photo Slideshow theme](docs/screenshots/slideshow.jpg) |
| **Sound Burger** | **Photo Slideshow** |

See [RELEASE.md](RELEASE.md) for version history and [LICENSE](LICENSE) for MIT license terms.

---

## Quick Start (Windows)

1. Download and unzip `discplay_v1.0.0.zip` into any folder you like.
2. Double-click **`DiscPlay.exe`**.
   - On first run, Windows SmartScreen may warn about an unsigned `.exe` — click **More info** -> **Run anyway**.
3. DiscPlay docks cleanly behind your desktop icons and places an icon in your Windows system tray (bottom-right taskbar).

---

## Using the Tray Menu

Click the DiscPlay icon in the taskbar tray to control everything:

- **Stop Listening / Start Listening** — Pause or resume live audio capture and the visualizer.
- **Identify Now** — Trigger an immediate song lookup on the current audio.
- **Auto-Identify** — Checked by default. Automatically detects new songs as they play and updates the display.
- **Set Album (Manual)…** — For vinyl, obscure CDs, or when you want to lock a specific album cover on screen. Enter a catalog number (e.g. `VICL-423`), a Discogs URL/ID, or `Artist Album`, pick a match, and press **Load**. Auto-Identify pauses while live audio visuals keep running; choose **Clear Manual** to resume Auto-Identify.
- **Input Device** — Pick which audio source DiscPlay listens to (current default marked `*`). Choose a microphone or webcam mic to hear your room/speakers, **Line-In** for a wired source, or **Stereo Mix** (if enabled in Windows Sound settings) to capture PC playback.
- **Theme** — Switch between the 5 built-in themes:
  1. **MiniDisc Bento** *(default)* — Dark slate hi-fi rack with CRT visualizer, dot-matrix EQ, and recent history.
  2. **Broadway Big Display** — Bold full-screen typography and large album art.
  3. **Flip Clock** — Midnight Olive split-flap clock with now-playing card.
  4. **Sound Burger** — Yellow portable turntable spinning your album art.
  5. **Photo Slideshow** — Full-screen gallery of your local photos (JPG, PNG, WebP, iPhone HEIC; videos and edit files skipped automatically) with a subtle bottom-right music overlay.
- **Theme Settings…** — Shown when the active theme has configurable settings (such as Photo Slideshow's photo folder, orientation filter, transition style, slide interval, and overlay style). Changes apply live when you click **Save**.
- **Recent Tracks** — View the last 10 identified songs and click any entry to copy it to your clipboard.
- **Window Mode / Desktop Mode** — Switch between desktop wallpaper mode and a normal frameless resizable window (drag the top bar to move, `F11` for fullscreen, `Space` to identify).
- **Exit DiscPlay** — Cleanly stops audio capture and closes DiscPlay.

---

## Your Saved Settings & Song History

DiscPlay keeps all personal data portable in a `cache\` folder created right beside `DiscPlay.exe`:

- `cache\app_state.json` — Remembers your last theme, input device, and Auto-Identify toggle across restarts.
- `cache\theme_config\<theme>.json` — Stores your per-theme settings (e.g. `slideshow.json`).
- `cache\play_history.log` — Append-only listening log with sortable `YYYY-MM-DD HH:MM:SS` timestamps.
- `cache\history.json` — Rolling last 10 tracks shown in the tray menu.

---

## Adding Custom Themes

Themes live as standalone folders in `ui\themes\<id>\` right next to `DiscPlay.exe`. Each pack contains `theme.json`, `theme.css`, and `theme.js`. Drop a new folder into `ui\themes\` and restart DiscPlay—it appears automatically in the **Theme** menu, and any `"settings"` declared in its `theme.json` automatically appear in **Theme Settings…**.

---

## Optional API Keys (`.dev.var`)

DiscPlay works out of the box with no accounts or keys. Two free optional keys unlock extra features:

1. **`DISCOGS_TOKEN`** *(recommended for CD/vinyl catalog-number lookups in Set Album Manual)*:
   - Sign in (or create a free account) on [Discogs](https://www.discogs.com/).
   - Open [Discogs Developer Settings](https://www.discogs.com/settings/developers) and click **Generate new token**.
   - Copy the personal access token.
2. **`AUDIOTAG_API_KEY`** *(optional fallback when Shazam misses — free tier includes 3 hours of audio/month)*:
   - Visit [AudioTag API](https://audiotag.info/api), sign up for a free account, and copy your API key from the dashboard.

Create a plain text file named `.dev.var` in the **same folder as `DiscPlay.exe`** (or `main.py` if running from source) and paste whichever keys you want to use:

```ini
DISCOGS_TOKEN=your_discogs_personal_access_token
AUDIOTAG_API_KEY=your_audiotag_key
```

Restart DiscPlay after saving `.dev.var`. Never share or commit `.dev.var` (it is already in `.gitignore`).

---

## FAQ

### 1. DiscPlay.exe fails on startup with Failed to resolve Python.Runtime.Loader.Initialize (Python.Runtime.dll)

When you download a .zip from GitHub and extract it with Windows Explorer, Windows stamps a **Mark of the Web** security flag onto the extracted .dll files, and .NET refuses to load Python.Runtime.dll.

**Fix:** Open PowerShell, unblock the unzipped folder (replace the path with your folder), and run DiscPlay.exe again:

`powershell
Get-ChildItem 'C:\path\to\discplay_v1.0.0' -Recurse | Unblock-File
`

*(Alternatively, right-click the downloaded discplay_v1.0.0.zip -> **Properties** -> check **Unblock** -> **OK**, then unzip again and run DiscPlay.exe.)*

### 2. How do I make DiscPlay listen to PC audio (Spotify, YouTube, etc.) instead of a microphone?

Enable Windows **Stereo Mix**, then select it in DiscPlay:

1. Press Win + R, type mmsys.cpl, and press **Enter** to open the classic Windows Sound panel.
2. Go to the **Recording** tab.
3. Right-click an empty spot in the device list and check **Show Disabled Devices**.
4. Right-click **Stereo Mix** and click **Enable**.
   - Keep your regular microphone set as the **Default Device** so video/voice calls keep using your mic instead of echoing PC audio.
5. Click **OK**, then **Exit DiscPlay** and launch it again so it refreshes the audio device list.
6. In the DiscPlay tray menu, open **Input Device** and choose **Stereo Mix** under **MME**, **Windows DirectSound**, or **Windows WASAPI** (avoid **WDM-KS**).

*Note: Stereo Mix works with your motherboard/Realtek speaker output (not separate USB or Bluetooth audio devices). To listen to a CD player, vinyl turntable, or room speakers again, simply switch **Input Device** back to your microphone.*

### 3. Why did all my PC sound disappear after changing Input Device?

Avoid choosing any **(Windows WDM-KS)** device in the Input Device menu. WDM-KS opens the audio hardware in exclusive low-level mode and can mute normal Windows playback.

Switch back to an **MME**, **Windows DirectSound**, or **Windows WASAPI** device in the tray menu, then pause and replay (or restart) your music app.

### 4. Songs aren't being recognized accurately through my webcam or desktop mic

Windows turns on **Audio enhancements** (voice clarity / noise suppression) on many mics by default, which strips out music frequencies. Open **Windows Settings -> System -> Sound -> [Your Microphone]** and set **Audio enhancements** to **Off**.

### 5. Why does Windows SmartScreen warn me on first launch?

DiscPlay.exe is an unsigned open-source release. Click **More info** -> **Run anyway**, or run directly from source using Python (see below).

### 6. How do I reset my settings or move DiscPlay to another folder?

All settings and play history live inside the cache\ folder beside DiscPlay.exe. You can move the whole folder anywhere, or quit DiscPlay and delete cache\ to start fresh.

### 7. How do I install extra theme packages without updating DiscPlay.exe?

1. Download the theme `.zip` (for example `discplay_theme_vinylwall_v1.0.0.zip` from the Releases page).
2. Extract it directly into the `ui\` folder next to `DiscPlay.exe`, so it creates `ui\themes\<theme-name>\` (for Vinyl Wall: `ui\themes\vinylwall\` with `theme.json`, `theme.css`, and `theme.js`).
3. Restart DiscPlay, then select the new theme under **Tray -> Theme**. No `DiscPlay.exe` update is needed.

---

## For Developers (Source & Release Build)

Run from source:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe main.py            # desktop wallpaper mode
.\.venv\Scripts\python.exe main.py --window   # normal window mode
.\.venv\Scripts\python.exe main.py --debug    # right-click > Inspect
```

Build a release zip (`release\discplay_v<VERSION>.zip`):

```powershell
.\build_release.ps1
```
