/* DiscPlay UI logic: talks to the Python API exposed by pywebview.
   Multi-theme: the active theme is stored on <html data-theme="..."> and in localStorage.
   Themes are registered in themes.js. Track text/cover are written to every element
   carrying the shared classes (.js-title, .js-cover, ...), so each theme view can
   render the same data in its own layout. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const all = (sel) => Array.from(document.querySelectorAll(sel));
  const els = {
    listen: $("btn-listen"), identify: $("btn-identify"), auto: $("chk-auto"), device: $("device"),
    min: $("btn-min"), full: $("btn-full"), close: $("btn-close"),
    theme: $("theme"), chrome: $("chrome"), hotzone: $("top-hotzone"),
    controls: $("shared-controls"),
    bwBadge: $("bw-badge"), bwSub: $("bw-sub"), bwUpper: $("bw-upper"), bwBleed: $("bw-bleed"),
    bwFallback: $("bw-fallback"), bwFallbackImg: $("bw-fallback-img"),
    hifiFallback: $("hifi-fallback"), hifiFallbackImg: $("hifi-fallback-img"),
    canvas: $("viz"), bwCanvas: $("bw-viz"),
  };

  let api = null;
  let listening = false;
  let shownTrackKey = null;
  let currentTrack = null;
  let lastState = { status: "Idle", identifying: false, listening: false };

  // ---- themes ----
  const THEMES = window.DISCPLAY_THEMES || [{ id: "broadway", label: "Broadway" }];
  const DEFAULT_THEME = window.DISCPLAY_DEFAULT_THEME || THEMES[0].id;
  const THEME_KEY = window.DISCPLAY_THEME_KEY || "discplay.theme";
  let theme = DEFAULT_THEME;

  function isTheme(id) { return THEMES.some((t) => t.id === id); }

  function applyTheme(id, save) {
    theme = isTheme(id) ? id : DEFAULT_THEME;
    document.documentElement.setAttribute("data-theme", theme);
    if (els.theme) els.theme.value = theme;
    // put the shared playback controls where this theme wants them
    const slot = $("slot-" + theme) || $("slot-chrome");
    if (slot && els.controls.parentElement !== slot) slot.appendChild(els.controls);
    if (theme !== "broadway") hideChrome(true);
    if (save) {
      try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* ignore */ }
    }
    reportTheme();
  }

  // tell Python which theme is active so the tray menu checkmark stays in sync
  function reportTheme() {
    if (!api || !api.set_theme) return;
    try { api.set_theme(theme); } catch (e) { /* ignore */ }
  }

  function initThemes() {
    if (els.theme) {
      els.theme.innerHTML = "";
      for (const t of THEMES) {
        const o = document.createElement("option");
        o.value = t.id;
        o.textContent = t.label;
        els.theme.appendChild(o);
      }
      els.theme.addEventListener("change", () => {
        applyTheme(els.theme.value, true);
        els.theme.blur();
      });
    }
    let saved = null;
    try { saved = localStorage.getItem(THEME_KEY); } catch (e) { /* ignore */ }
    applyTheme(saved && isTheme(saved) ? saved : DEFAULT_THEME, false);
  }

  // ---- desktop background mode (controlled from the tray icon) ----
  // In "desktop" mode the window sits behind the desktop icons, so the hover
  // title bar and playback controls are hidden (CSS: html[data-mode="desktop"]).
  let appMode = "window";
  let seenThemeRev = null;
  function applyMode(mode) {
    appMode = mode === "desktop" ? "desktop" : "window";
    document.documentElement.setAttribute("data-mode", appMode);
    if (appMode === "desktop") hideChrome(true);
  }
  function syncFromPython(st) {
    if (st.mode && st.mode !== appMode) applyMode(st.mode);
    if (typeof st.theme_rev === "number") {
      if (seenThemeRev === null) seenThemeRev = st.theme_rev;
      else if (st.theme_rev !== seenThemeRev) {
        seenThemeRev = st.theme_rev;
        if (st.theme && st.theme !== theme) applyTheme(st.theme, true);
      }
    }
    if (st.device_id != null && els.device && els.device.options.length &&
        document.activeElement !== els.device && els.device.value !== String(st.device_id)) {
      const want = String(st.device_id);
      if (Array.from(els.device.options).some((o) => o.value === want)) els.device.value = want;
    }
  }

  // ---- Broadway auto-hiding chrome ----
  let chromeHideTimer = null;
  function showChrome() {
    if (chromeHideTimer) { clearTimeout(chromeHideTimer); chromeHideTimer = null; }
    els.chrome.classList.add("is-visible");
  }
  function hideChrome(now) {
    if (chromeHideTimer) { clearTimeout(chromeHideTimer); chromeHideTimer = null; }
    if (now) { els.chrome.classList.remove("is-visible"); return; }
    chromeHideTimer = setTimeout(() => {
      // keep it open while a dropdown / control inside has focus
      if (els.chrome.contains(document.activeElement) && document.activeElement !== document.body) return;
      els.chrome.classList.remove("is-visible");
    }, 450);
  }
  function wireChrome() {
    els.hotzone.addEventListener("mouseenter", showChrome);
    els.chrome.addEventListener("mouseenter", showChrome);
    els.chrome.addEventListener("mouseleave", () => hideChrome(false));
    els.chrome.addEventListener("focusout", () => hideChrome(false));
    window.addEventListener("mousemove", (e) => {
      if (theme !== "broadway") return;
      if (e.clientY <= 6) showChrome();
      else if (e.clientY > els.chrome.offsetHeight + 8 && !els.chrome.matches(":hover")) hideChrome(false);
    });
  }

  // ---- visualizer state (smoothed toward the latest Python values) ----
  const BANDS = 32;
  let targetBands = new Array(BANDS).fill(0);
  let shownBands = new Array(BANDS).fill(0);
  let peaks = new Array(BANDS).fill(0);
  let targetWave = new Array(128).fill(0);
  let shownWave = new Array(128).fill(0);

  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  function prepCanvas(c) {
    const dpr = window.devicePixelRatio || 1;
    const w = c.clientWidth, h = c.clientHeight;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr);
      c.height = Math.round(h * dpr);
    }
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  function stepSmoothing() {
    for (let i = 0; i < BANDS; i++) {
      shownBands[i] += (targetBands[i] - shownBands[i]) * 0.35;
      peaks[i] = Math.max(shownBands[i], peaks[i] - 0.006);
    }
    for (let i = 0; i < shownWave.length; i++) {
      shownWave[i] += ((targetWave[i] || 0) - shownWave[i]) * 0.4;
    }
  }

  // original warm hi-fi bars + waveform
  function drawHifi(c) {
    const { ctx, w, h } = prepCanvas(c);
    ctx.clearRect(0, 0, w, h);
    const accent = css("--accent") || "#d98c3f";
    const soft = css("--accent-soft") || "#8c5a2b";
    const ink = css("--ink") || "#f1e2c8";

    const gap = 4;
    const bw = (w - gap * (BANDS - 1)) / BANDS;
    const maxH = h * 0.92;
    const grad = ctx.createLinearGradient(0, h, 0, 0);
    grad.addColorStop(0, soft);
    grad.addColorStop(1, accent);
    ctx.fillStyle = grad;
    for (let i = 0; i < BANDS; i++) {
      const bh = Math.max(2, shownBands[i] * maxH);
      const x = i * (bw + gap);
      ctx.globalAlpha = 0.85;
      ctx.fillRect(x, h - bh, bw, bh);
      const py = h - Math.max(2, peaks[i] * maxH) - 3;
      ctx.globalAlpha = 0.7;
      ctx.fillStyle = ink;
      ctx.fillRect(x, py, bw, 1.5);
      ctx.fillStyle = grad;
    }
    ctx.globalAlpha = 1;

    ctx.beginPath();
    const mid = h * 0.5;
    for (let i = 0; i < shownWave.length; i++) {
      const x = (i / (shownWave.length - 1)) * w;
      const y = mid - shownWave[i] * h * 0.32;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = ink;
    ctx.globalAlpha = 0.55;
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.globalAlpha = 1;
  }

  // Broadway segmented LED equalizer: cyan -> amber -> rose, with peak-hold caps
  const LED_STOPS = [
    [0.0, [56, 232, 214]],   // #38E8D6
    [0.62, [255, 179, 71]],  // #FFB347
    [1.0, [255, 77, 109]],   // #FF4D6D
  ];
  function ledColor(t) {
    t = Math.max(0, Math.min(1, t));
    for (let s = 1; s < LED_STOPS.length; s++) {
      const [t1, c1] = LED_STOPS[s];
      if (t <= t1) {
        const [t0, c0] = LED_STOPS[s - 1];
        const k = (t - t0) / (t1 - t0);
        const r = Math.round(c0[0] + (c1[0] - c0[0]) * k);
        const g = Math.round(c0[1] + (c1[1] - c0[1]) * k);
        const b = Math.round(c0[2] + (c1[2] - c0[2]) * k);
        return "rgb(" + r + "," + g + "," + b + ")";
      }
    }
    return "rgb(255,77,109)";
  }
  let ledPalette = [];
  function ledPaletteFor(rows) {
    if (ledPalette.length !== rows) {
      ledPalette = [];
      for (let r = 0; r < rows; r++) ledPalette.push(ledColor(rows > 1 ? r / (rows - 1) : 0));
    }
    return ledPalette;
  }

  function drawBroadwayLed(c) {
    const { ctx, w, h } = prepCanvas(c);
    ctx.clearRect(0, 0, w, h);
    if (w < 4 || h < 4) return;

    const gap = Math.max(2, w * 0.009);
    const bw = (w - gap * (BANDS - 1)) / BANDS;
    // segment geometry: crisp horizontal LED blocks with small gaps
    let segH = Math.max(2, Math.round(h / 16));
    let segGap = Math.max(1, Math.round(segH * 0.38));
    const rows = Math.max(4, Math.floor((h + segGap) / (segH + segGap)));
    segH = (h - segGap * (rows - 1)) / rows;
    const palette = ledPaletteFor(rows);
    const glow = Math.max(3, segH * 1.2);

    for (let i = 0; i < BANDS; i++) {
      const x = i * (bw + gap);
      const litF = shownBands[i] * rows;
      const lit = Math.floor(litF);
      const peakRow = Math.min(rows - 1, Math.floor(peaks[i] * rows));
      for (let r = 0; r < rows; r++) {
        const y = h - (r + 1) * segH - r * segGap;
        const col = palette[r];
        if (r < lit) {
          ctx.globalAlpha = 0.95;
          ctx.shadowColor = col;
          ctx.shadowBlur = glow;
          ctx.fillStyle = col;
          ctx.fillRect(x, y, bw, segH);
        } else if (r === lit && litF - lit > 0.05 && r < rows) {
          // partial top segment fades in smoothly
          ctx.shadowBlur = 0;
          ctx.globalAlpha = 0.10 + 0.8 * (litF - lit);
          ctx.fillStyle = col;
          ctx.fillRect(x, y, bw, segH);
        } else {
          // unlit LED
          ctx.shadowBlur = 0;
          ctx.globalAlpha = 0.09;
          ctx.fillStyle = col;
          ctx.fillRect(x, y, bw, segH);
        }
      }
      // peak-hold cap
      if (peaks[i] > 0.015) {
        const y = h - (peakRow + 1) * segH - peakRow * segGap;
        const col = palette[peakRow];
        ctx.shadowColor = col;
        ctx.shadowBlur = glow * 1.4;
        ctx.globalAlpha = 1;
        ctx.fillStyle = col;
        ctx.fillRect(x, y, bw, Math.max(1.5, segH * 0.55));
        ctx.shadowBlur = 0;
        ctx.globalAlpha = 0.55;
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(x, y, bw, Math.max(1, segH * 0.18));
      }
    }
    ctx.shadowBlur = 0;
    ctx.globalAlpha = 1;
  }

  function draw() {
    stepSmoothing();
    if (theme === "hifi" && els.canvas) drawHifi(els.canvas);
    else if (theme === "broadway" && els.bwCanvas) drawBroadwayLed(els.bwCanvas);
    requestAnimationFrame(draw);
  }

  // ---- polling Python ----
  async function pollSpectrum() {
    if (!api) return;
    try {
      const s = await api.get_spectrum();
      if (s && Array.isArray(s.bands)) targetBands = s.bands;
      if (s && Array.isArray(s.wave)) targetWave = s.wave;
    } catch (e) { /* window closing */ }
  }

  function setText(sel, text) { for (const el of all(sel)) el.textContent = text; }

  function dominantColor(img) {
    try {
      const c = document.createElement("canvas");
      c.width = 16; c.height = 16;
      const ctx = c.getContext("2d");
      ctx.drawImage(img, 0, 0, 16, 16);
      const d = ctx.getImageData(0, 0, 16, 16).data;
      let r = 0, g = 0, b = 0, n = 0;
      for (let i = 0; i < d.length; i += 4) { r += d[i]; g += d[i + 1]; b += d[i + 2]; n++; }
      return "rgb(" + Math.round(r / n) + "," + Math.round(g / n) + "," + Math.round(b / n) + ")";
    } catch (e) { return null; }
  }

  // ---- no-match fallback artwork ----
  let fallbackMissing = false;
  function wireFallbackImages() {
    const pairs = [
      [els.bwFallbackImg, $("bw-fallback-builtin")],
      [els.hifiFallbackImg, $("hifi-fallback-builtin")],
    ];
    for (const [img, builtin] of pairs) {
      if (!img) continue;
      img.addEventListener("error", () => {
        fallbackMissing = true;
        for (const [i2, b2] of pairs) {
          if (i2) i2.hidden = true;
          if (b2) b2.hidden = false;
        }
      });
    }
  }
  let fallbackShown = false;
  function showFallback(on) {
    fallbackShown = on;
    for (const box of [els.bwFallback, els.hifiFallback]) {
      if (box) box.hidden = !on;
    }
    if (on) {
      // hide real covers / standby placeholders while the fallback is up
      for (const img of all(".js-cover")) img.hidden = true;
      for (const ph of all(".js-placeholder")) ph.hidden = true;
      if (els.bwFallbackImg && !fallbackMissing) {
        els.bwUpper.classList.add("has-art");
        els.bwBleed.style.backgroundImage = 'url("' + els.bwFallbackImg.getAttribute("src") + '")';
      }
    }
  }

  function showStandby() {
    shownTrackKey = null;
    currentTrack = null;
    showFallback(false);
    setText(".js-title", "Waiting for music");
    setText(".js-artist", "\u00a0");
    setText(".js-meta", "\u00a0");
    if (els.bwSub) els.bwSub.textContent = "\u00a0";
    setCovers("");
  }

  function showNoMatch() {
    if (shownTrackKey === "__nomatch__") return;
    shownTrackKey = "__nomatch__";
    currentTrack = null;
    setCovers("");
    showFallback(true);
    setText(".js-title", "Now Playing");
    setText(".js-artist", "Unidentified track");
    setText(".js-meta", "Press Space to retry");
    if (els.bwSub) els.bwSub.textContent = "Unidentified track \u2014 press Space to retry";
  }

  function setCovers(artwork) {
    if (fallbackShown && artwork) showFallback(false);
    for (const img of all(".js-cover")) {
      if (artwork) {
        img.src = artwork;
        img.hidden = false;
      } else {
        img.hidden = true;
        img.removeAttribute("src");
      }
    }
    for (const ph of all(".js-placeholder")) ph.hidden = !!artwork;
    if (artwork) {
      els.bwUpper.classList.add("has-art");
      els.bwBleed.style.backgroundImage = 'url("' + artwork + '")';
    } else {
      els.bwUpper.classList.remove("has-art");
      els.bwBleed.style.backgroundImage = "";
    }
  }

  const bwCover = $("bw-cover");
  if (bwCover) {
    bwCover.addEventListener("load", () => {
      const col = dominantColor(bwCover);
      if (col) els.bwUpper.style.setProperty("--bw-glow", col);
    });
  }

  function renderTrack(track) {
    currentTrack = track || null;
    if (!track) return;
    const key = track.key || (track.artist + "|" + track.title);
    if (key === shownTrackKey) return;
    shownTrackKey = key;
    setText(".js-title", track.title || "Unknown title");
    setText(".js-artist", track.artist || "");
    const meta = [track.album, track.year, track.genre].filter(Boolean).join("  ·  ");
    setText(".js-meta", meta || " ");
    if (els.bwSub) {
      els.bwSub.textContent = [track.artist, track.album].filter(Boolean).join("  ·  ") || "\u00a0";
    }
    setCovers(track.artwork || "");
    showFallback(false);
  }

  function updateBadge() {
    if (!els.bwBadge) return;
    const st = lastState;
    let text = "STANDBY";
    if (st.identifying) text = "IDENTIFYING\u2026";
    else if (st.no_match && !st.track) text = st.listening ? "LIVE \u00b7 NO MATCH" : "NO MATCH";
    else if (st.listening) text = "MIC IN \u00b7 LIVE";
    els.bwBadge.textContent = text;
    els.bwBadge.classList.toggle("is-busy", !!st.identifying);
  }

  async function pollState() {
    if (!api) return;
    try {
      const st = await api.get_state();
      listening = !!st.listening;
      lastState = st;
      syncFromPython(st);
      els.listen.textContent = listening ? "Stop" : "Listen";
      els.listen.classList.toggle("is-on", listening);
      els.identify.disabled = !listening || !!st.identifying;
      setText(".js-status", st.status || "");
      els.auto.checked = !!st.auto;
      if (st.no_match && !st.track) showNoMatch();
      else if (st.track) renderTrack(st.track);
      else if (shownTrackKey === "__nomatch__") showStandby();
      else if (!st.track && shownTrackKey !== null && !st.listening) showStandby();
      updateBadge();
    } catch (e) { /* window closing */ }
  }

  async function loadDevices() {
    const res = await api.get_devices();
    els.device.innerHTML = "";
    const list = (res && res.devices) || [];
    if (!list.length) {
      const o = document.createElement("option");
      o.textContent = "No input devices";
      els.device.appendChild(o);
      return;
    }
    for (const d of list) {
      const o = document.createElement("option");
      o.value = String(d.id);
      o.textContent = d.name + " (" + d.hostapi + ")" + (d.default ? " *" : "");
      if (d.default) o.selected = true;
      els.device.appendChild(o);
    }
  }

  function selectedDevice() {
    const v = els.device.value;
    return v === "" ? null : parseInt(v, 10);
  }

  function isTypingTarget(t) {
    return t && (t.tagName === "SELECT" || t.tagName === "INPUT" || t.tagName === "TEXTAREA");
  }

  function wire() {
    els.listen.addEventListener("click", async () => {
      if (listening) await api.stop_listening();
      else {
        const r = await api.start_listening(selectedDevice());
        if (r && !r.ok) setText(".js-status", "Audio error: " + r.error);
      }
      els.listen.blur();
      pollState();
    });
    els.device.addEventListener("change", async () => {
      if (listening) await api.start_listening(selectedDevice());
    });
    els.identify.addEventListener("click", async () => {
      const r = await api.identify_now();
      if (r && !r.ok) setText(".js-status", r.error);
      els.identify.blur();
      pollState();
    });
    els.auto.addEventListener("change", () => api.set_auto_identify(els.auto.checked));
    els.min.addEventListener("click", () => api.minimize_window());
    els.full.addEventListener("click", () => api.toggle_fullscreen());
    els.close.addEventListener("click", () => api.close_window());
    window.addEventListener("keydown", (e) => {
      if (e.key === "F11") { e.preventDefault(); api.toggle_fullscreen(); }
      if (e.key === " " && !isTypingTarget(e.target)) { e.preventDefault(); els.identify.click(); }
    });
  }

  async function init() {
    api = window.pywebview.api;
    reportTheme();
    wire();
    wireChrome();
    await loadDevices();
    await pollState();
    setInterval(pollSpectrum, 33); // ~30 Hz updates from Python; canvas interpolates at 60 fps
    setInterval(pollState, 500);
  }

  wireFallbackImages();
  initThemes();
  window.addEventListener("pywebviewready", init);
  requestAnimationFrame(draw);
})();
