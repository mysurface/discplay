/* MiniDisc Bento pack (Dark Slate). The host runs this file only while active.
   mount(root, live) builds the bento. render(state) shows the song.
   unmount() stops the animation. live.bands and live.wave are the host's latest snapshot. */
(function () {
  "use strict";

  const BANDS = 32;
  const EQ_COLS = 16;
  const EQ_ROWS = 8;
  const WAVE = 128;
  const FALLBACK = "themes/broadway/broadway_fallback_cover.jpg";
  const HISTORY_KEY = "discplay.bento.history";
  const HISTORY_MAX = 40;
  const THUMB_PX = 96;
  const DARK = {
    line: "#2A363B",
    aqua: "#5EB0C2",
    phos: "#7FE0D0",
  };
  const MARKUP = [
    '<div class="md-viewport">',
    '  <div class="md-stage">',
    '    <div class="md-glow"></div>',
    '    <div class="md-head">',
    '      <span class="md-brand">DISCPLAY <span>MD-9</span></span>',
    "    </div>",
    '    <div class="md-grid">',
    '      <div class="md-card md-monitor">',
    '        <div class="md-bezel">',
    '          <div class="md-crt">',
    '            <div class="md-screen-art">',
    '              <div class="md-cover-box">',
    '                <img class="md-cover js-cover" alt="" hidden />',
    '                <div class="md-standby js-placeholder">',
    '                  <span class="md-standby-name">DISCPLAY</span>',
    '                  <span class="md-standby-rule"></span>',
    '                  <span class="md-standby-sub">WAITING FOR MUSIC</span>',
    "                </div>",
    '                <div class="md-fallback" hidden>',
    '                  <img class="md-fallback-img" src="' + FALLBACK + '" alt="" />',
    '                  <div class="md-fallback-builtin" hidden>',
    '                    <span class="md-fallback-onair">ON AIR</span>',
    "                    <span>NOW PLAYING</span>",
    "                  </div>",
    "                </div>",
    "              </div>",
    "            </div>",
    '            <div class="md-scan"></div>',
    '            <div class="md-vignette"></div>',
    '            <div class="md-reflect"></div>',
    '            <div class="md-osd js-osd">\u25a0 STOP</div>',
    "          </div>",
    "        </div>",
    '        <div class="md-monitor-foot">',
    '          <span class="md-pill js-pill">\u25cf STANDBY</span>',
    '          <span class="md-auto js-auto">AUTO-ID ON</span>',
    '          <span class="md-foot-status js-status">Idle</span>',
    '          <span class="md-spin js-spin"></span>',
    "        </div>",
    "      </div>",
    '      <div class="md-card md-meta">',
    '        <div class="md-meta-head">',
    '          <div class="md-label js-track-label">TRACK \u00b7 SP \u00b7 STEREO</div>',
    '          <div class="md-time"><span class="js-time">--:--</span><small class="js-time-total">&nbsp;</small></div>',
    "        </div>",
    '        <div class="md-title js-title">Waiting for music</div>',
    '        <div class="md-artist js-artist">&nbsp;</div>',
    '        <div class="md-progress"><div class="md-progress-fill js-progress"></div></div>',
    "      </div>",
    '      <div class="md-card md-history">',
    '        <div class="md-history-head">',
    '          <span class="md-label">HISTORY</span>',
    '          <span class="md-label md-history-count js-history-count"></span>',
    "        </div>",
    '        <div class="md-history-list js-history"></div>',
    "      </div>",
    '      <div class="md-card md-audio">',
    '        <div class="md-eq">',
    '          <div class="md-label">DOT MATRIX EQ</div>',
    '          <div class="md-eq-plot"><canvas id="md-eq"></canvas></div>',
    "        </div>",
    '        <div class="md-scope">',
    '          <div class="md-label">OSCILLOSCOPE</div>',
    '          <div class="md-scope-screen"><canvas id="md-scope"></canvas><div class="md-scope-grid"></div></div>',
    "        </div>",
    "      </div>",
    "    </div>",
    "  </div>",
    "</div>",
  ].join("\n");

  let root = null;
  let live = null;
  let alive = false;
  let raf = 0;
  let ro = null;
  let eqCanvas = null;
  let scopeCanvas = null;
  let shownTrackKey = null;
  let fallbackShown = false;
  let fallbackMissing = false;
  let clock = null; // { base: seconds into the song at t0, t0: ms, duration: seconds or null }
  let currentHistoryId = null;
  let lastClockText = "";
  const shownBands = new Array(BANDS).fill(0);
  const peaks = new Array(BANDS).fill(0);
  const shownWave = new Array(WAVE).fill(0);

  function q(sel) { return root ? root.querySelector(sel) : null; }
  function qa(sel) { return root ? Array.from(root.querySelectorAll(sel)) : []; }
  function setText(sel, text) { for (const el of qa(sel)) el.textContent = text; }

  function mount(stage, snapshot) {
    live = snapshot;
    alive = true;
    shownTrackKey = null;
    fallbackShown = false;
    fallbackMissing = false;
    clock = null;
    lastClockText = "";
    stage.innerHTML = MARKUP;
    root = stage;
    eqCanvas = q("#md-eq");
    scopeCanvas = q("#md-scope");
    const img = q(".md-fallback-img");
    const builtin = q(".md-fallback-builtin");
    if (img) {
      const fail = () => {
        fallbackMissing = true;
        img.hidden = true;
        if (builtin) builtin.hidden = false;
      };
      img.addEventListener("error", fail);
      if (img.complete && img.naturalWidth === 0) fail();
    }
    renderHistory();
    const hbox = q(".js-history");
    if (hbox) hbox.addEventListener("click", onHistoryClick);
    const mdStage = q(".md-stage");
    if (typeof ResizeObserver === "function" && mdStage) {
      ro = new ResizeObserver(onResize);
      ro.observe(mdStage);
    }
    window.addEventListener("resize", onResize);
    fitAllText();
    raf = requestAnimationFrame(frame);
  }

  function unmount() {
    alive = false;
    if (raf) cancelAnimationFrame(raf);
    if (ro) { ro.disconnect(); ro = null; }
    window.removeEventListener("resize", onResize);
    raf = 0;
    eqCanvas = null;
    scopeCanvas = null;
    root = null;
    live = null;
    shownTrackKey = null;
    fallbackShown = false;
    clock = null;
  }

  // Long titles shrink a little (down to 62%) before the ellipsis is used,
  // so ordinary names stay whole across the full card width.
  function fitText(sel, baseCqw) {
    const el = q(sel);
    const stage = q(".md-stage");
    if (!el || !stage) return;
    const sw = stage.clientWidth;
    if (!sw) return;
    const base = (sw * baseCqw) / 100;
    el.style.fontSize = base + "px";
    const avail = el.clientWidth;
    if (!avail || el.scrollWidth <= avail) return;
    const size = Math.max(base * 0.62, (base * avail) / el.scrollWidth);
    el.style.fontSize = size + "px";
  }

  function fitAllText() {
    fitText(".js-title", 3);
  }

  function onResize() {
    if (!alive) return;
    fitAllText();
  }

  // ---- history playlist (cached in localStorage, newest first) ----
  function trackId(track) {
    if (track.key) return String(track.key);
    return ((track.artist || "") + "|" + (track.title || "")).toLowerCase();
  }

  function loadHistory() {
    try {
      const raw = localStorage.getItem(HISTORY_KEY);
      const list = raw ? JSON.parse(raw) : [];
      return Array.isArray(list) ? list.filter((e) => e && typeof e === "object" && e.id) : [];
    } catch (e) {
      return [];
    }
  }

  function saveHistory(list) {
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(list));
    } catch (e) {
      // Storage full: drop the oldest half and try once more.
      try { localStorage.setItem(HISTORY_KEY, JSON.stringify(list.slice(0, Math.ceil(list.length / 2)))); } catch (err) { /* ignore */ }
    }
  }

  function hhmm(ms) {
    const d = new Date(ms);
    const h = d.getHours();
    const mi = d.getMinutes();
    return (h < 10 ? "0" : "") + h + ":" + (mi < 10 ? "0" : "") + mi;
  }

  // Small square thumbnail so 40 cached covers stay far below the storage limit.
  function makeThumb(src, done) {
    if (!src) { done(""); return; }
    const img = new Image();
    img.onload = () => {
      try {
        const c = document.createElement("canvas");
        c.width = THUMB_PX;
        c.height = THUMB_PX;
        const ctx = c.getContext("2d");
        const side = Math.min(img.naturalWidth, img.naturalHeight) || 1;
        const sx = ((img.naturalWidth || side) - side) / 2;
        const sy = ((img.naturalHeight || side) - side) / 2;
        ctx.drawImage(img, sx, sy, side, side, 0, 0, THUMB_PX, THUMB_PX);
        done(c.toDataURL("image/jpeg", 0.82));
      } catch (e) {
        done("");
      }
    };
    img.onerror = () => done("");
    img.src = src;
  }

  function addHistory(track) {
    const id = trackId(track);
    const list = loadHistory();
    const at = list.findIndex((e) => e.id === id);
    const prev = at >= 0 ? list[at] : null;
    if (at >= 0) list.splice(at, 1);
    // Same song already at the top (theme switched back, app restarted): keep its time.
    const stayTop = at == 0;
    const entry = {
      id: id,
      title: track.title || "Unknown title",
      artist: track.artist || "",
      album: track.album || "",
      year: track.year || "",
      thumb: prev && prev.thumb ? prev.thumb : "",
      at: stayTop && prev.at ? prev.at : Date.now(),
    };
    list.unshift(entry);
    if (list.length > HISTORY_MAX) list.length = HISTORY_MAX;
    saveHistory(list);
    renderHistory();
    if (!entry.thumb && track.artwork) {
      makeThumb(track.artwork, (thumb) => {
        if (!thumb) return;
        const now = loadHistory();
        const hit = now.find((e) => e.id === id);
        if (!hit) return;
        hit.thumb = thumb;
        saveHistory(now);
        if (alive) renderHistory();
      });
    }
  }

  // ---- click a history row to copy "Artist - Title" (Window mode only;
  // on the desktop, clicks go to the desktop icons, so use the tray menu) ----
  function historyCopyText(e) {
    const artist = String((e && e.artist) || "").trim();
    const title = String((e && e.title) || "").trim();
    if (artist && title) return artist + " - " + title;
    return artist || title;
  }

  function isWindowMode() {
    return document.documentElement.getAttribute("data-mode") !== "desktop";
  }

  function copyText(text) {
    const api = window.pywebview && window.pywebview.api;
    if (api && typeof api.copy_text === "function") {
      return Promise.resolve(api.copy_text(text)).then(
        (r) => !!(r && r.ok),
        () => fallbackCopy(text)
      );
    }
    return Promise.resolve(fallbackCopy(text));
  }

  function fallbackCopy(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).then(() => true, () => legacyCopy(text));
    }
    return legacyCopy(text);
  }

  function legacyCopy(text) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (e) {
      return false;
    }
  }

  function flashCopied(row, ok) {
    let pill = row.querySelector(".md-copied");
    if (!pill) {
      pill = document.createElement("span");
      pill.className = "md-copied";
      row.appendChild(pill);
    }
    pill.textContent = ok ? "COPIED" : "COPY FAILED";
    pill.classList.toggle("is-failed", !ok);
    row.classList.add("is-copied");
    clearTimeout(row._copiedTimer);
    row._copiedTimer = setTimeout(() => {
      row.classList.remove("is-copied");
    }, 1200);
  }

  function onHistoryClick(ev) {
    if (!isWindowMode()) return;
    const row = ev.target && ev.target.closest ? ev.target.closest(".md-hrow") : null;
    if (!row || !row._copyText) return;
    copyText(row._copyText).then((ok) => {
      if (alive && row.isConnected) flashCopied(row, ok);
    });
  }

  function renderHistory() {
    const box = q(".js-history");
    if (!box) return;
    const list = loadHistory();
    box.textContent = "";
    setText(".js-history-count", list.length ? String(list.length) : "");
    if (!list.length) {
      const empty = document.createElement("div");
      empty.className = "md-history-empty";
      empty.textContent = "No tracks detected yet";
      box.appendChild(empty);
      return;
    }
    list.forEach((e, i) => {
      const row = document.createElement("div");
      row.className = "md-hrow" + (i === 0 && e.id === currentHistoryId ? " is-current" : "");
      row._copyText = historyCopyText(e);
      row.title = row._copyText;
      const thumb = document.createElement("div");
      thumb.className = "md-hthumb";
      if (e.thumb) {
        const img = document.createElement("img");
        img.alt = "";
        img.src = e.thumb;
        img.addEventListener("error", () => { img.remove(); });
        thumb.appendChild(img);
      }
      const text = document.createElement("div");
      text.className = "md-htext";
      const title = document.createElement("div");
      title.className = "md-htitle";
      title.textContent = e.title || "Unknown title";
      const artist = document.createElement("div");
      artist.className = "md-hartist";
      artist.textContent = e.artist || "\u00a0";
      const meta = document.createElement("div");
      meta.className = "md-hmeta";
      // The column is narrow, so the third line shows album and year; the
      // detected time is only shown when neither is known.
      const bits = [e.album, e.year].filter(Boolean).join(" \u00b7 ");
      meta.textContent = bits || hhmm(e.at || Date.now());
      text.appendChild(title);
      text.appendChild(artist);
      text.appendChild(meta);
      row.appendChild(thumb);
      row.appendChild(text);
      box.appendChild(row);
    });
  }

  function showFallback(on) {
    fallbackShown = on;
    const box = q(".md-fallback");
    if (box) box.hidden = !on;
    if (!on) return;
    for (const img of qa(".js-cover")) img.hidden = true;
    for (const ph of qa(".js-placeholder")) ph.hidden = true;
  }

  function setCovers(artwork) {
    if (fallbackShown && artwork) showFallback(false);
    for (const img of qa(".js-cover")) {
      if (artwork) {
        img.src = artwork;
        img.hidden = false;
      } else {
        img.hidden = true;
        img.removeAttribute("src");
      }
    }
    for (const ph of qa(".js-placeholder")) ph.hidden = !!artwork;
  }

  function fmt(seconds) {
    seconds = Math.max(0, Math.floor(seconds));
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return (m < 10 ? "0" : "") + m + ":" + (s < 10 ? "0" : "") + s;
  }

  function num(v) {
    const n = Number(v);
    return v === null || v === undefined || v === "" || !isFinite(n) ? null : n;
  }

  // Shazam's offset is the song position where the recognised clip starts, and
  // the clip had ended by the time the match arrived, so "now" is about
  // offset + clip length. The counter runs on from there.
  function startClock(track) {
    const offset = num(track.offset_s);
    const clip = num(track.clip_len_s);
    const duration = num(track.duration_s);
    clock = {
      base: offset !== null ? offset + (clip !== null ? clip : 10) : 0,
      t0: Date.now(),
      duration: duration !== null && duration > 0 ? duration : null,
    };
    lastClockText = "";
  }

  function tickClock() {
    const timeEl = q(".js-time");
    const totalEl = q(".js-time-total");
    const fill = q(".js-progress");
    if (!timeEl) return;
    let text = "--:--";
    let total = "\u00a0";
    let pct = 0;
    if (clock) {
      let pos = clock.base + (Date.now() - clock.t0) / 1000;
      if (clock.duration !== null) pos = Math.min(pos, clock.duration);
      text = fmt(pos);
      if (clock.duration !== null) {
        total = "/ " + fmt(clock.duration);
        pct = Math.max(0, Math.min(1, pos / clock.duration)) * 100;
      }
    }
    const stamp = text + "|" + total + "|" + pct.toFixed(1);
    if (stamp === lastClockText) return;
    lastClockText = stamp;
    timeEl.textContent = text;
    if (totalEl) totalEl.textContent = total;
    if (fill) fill.style.width = pct.toFixed(1) + "%";
  }

  function showStandby() {
    shownTrackKey = null;
    showFallback(false);
    setText(".js-track-label", "TRACK \u00b7 SP \u00b7 STEREO");
    setText(".js-title", "Waiting for music");
    setText(".js-artist", "\u00a0");
    setCovers("");
    clock = null;
    fitAllText();
  }

  function showNoMatch() {
    if (shownTrackKey === "__nomatch__") return;
    shownTrackKey = "__nomatch__";
    setCovers("");
    showFallback(true);
    setText(".js-track-label", "TRACK \u00b7 NO MATCH");
    setText(".js-title", "Now Playing");
    setText(".js-artist", "Unidentified track \u2014 press Space to retry");
    clock = null;
    fitAllText();
  }

  function showTrack(track) {
    const key = track.key || ((track.artist || "") + "|" + (track.title || ""));
    if (key === shownTrackKey) return;
    shownTrackKey = key;
    const meta = [track.album, track.year, track.genre].filter(Boolean).join(" \u00b7 ");
    setText(".js-track-label", meta ? meta.toUpperCase() : "TRACK \u00b7 SP \u00b7 STEREO");
    setText(".js-title", track.title || "Unknown title");
    setText(".js-artist", track.artist || "\u00a0");
    fitAllText();
    setCovers(track.artwork || "");
    showFallback(false);
    startClock(track);
    currentHistoryId = trackId(track);
    addHistory(track);
  }

  function updateIndicators(state) {
    const pill = q(".js-pill");
    const osd = q(".js-osd");
    const spin = q(".js-spin");
    let pillText = "\u25cf STANDBY";
    let osdText = "\u25a0 STOP";
    if (state.identifying) {
      pillText = "\u25cf IDENTIFYING\u2026";
      osdText = "\u25b6 IDENTIFY";
    } else if (state.listening) {
      pillText = state.no_match && !state.track ? "\u25cf LISTENING \u00b7 NO MATCH" : "\u25cf LISTENING";
      osdText = state.track ? "\u25b6 PLAY" : "\u25b6 LISTEN";
    }
    if (pill) {
      pill.textContent = pillText;
      pill.classList.toggle("is-idle", !state.listening && !state.identifying);
      pill.classList.toggle("is-busy", !!state.identifying);
    }
    if (osd) {
      osd.textContent = osdText;
      osd.classList.toggle("is-busy", !!state.identifying);
    }
    if (spin) spin.classList.toggle("is-live", !!state.listening);
    const auto = q(".js-auto");
    if (auto) {
      auto.textContent = state.auto ? "AUTO-ID ON" : "AUTO-ID OFF";
      auto.classList.toggle("is-off", !state.auto);
    }
  }

  function render(state) {
    if (!root || !state) return;
    const rawStatus = String(state.status || "");
    setText(".js-status", /^error\b|failed|rate.?limit|https?:|exception|timeout|traceback/i.test(rawStatus) ? "" : rawStatus);
    if (state.no_match && !state.track) showNoMatch();
    else if (state.track) showTrack(state.track);
    else if (shownTrackKey === "__nomatch__") showStandby();
    else if (!state.track && shownTrackKey !== null && !state.listening) showStandby();
    updateIndicators(state);
    tickClock();
  }

  function prepCanvas(c) {
    const dpr = window.devicePixelRatio || 1;
    const w = c.clientWidth;
    const h = c.clientHeight;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr);
      c.height = Math.round(h * dpr);
    }
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx: ctx, w: w, h: h };
  }

  function stepSmoothing() {
    const bands = (live && live.bands) || [];
    const wave = (live && live.wave) || [];
    for (let i = 0; i < BANDS; i++) {
      const target = bands[i] || 0;
      shownBands[i] += (target - shownBands[i]) * 0.35;
      peaks[i] = Math.max(shownBands[i], peaks[i] - 0.006);
    }
    for (let i = 0; i < shownWave.length; i++) {
      shownWave[i] += ((wave[i] || 0) - shownWave[i]) * 0.4;
    }
  }

  function columnLevel(arr, col) {
    const per = BANDS / EQ_COLS;
    let v = 0;
    for (let k = 0; k < per; k++) v = Math.max(v, arr[col * per + k] || 0);
    return v;
  }

  function drawEq() {
    if (!eqCanvas || eqCanvas.isConnected === false) return;
    const view = prepCanvas(eqCanvas);
    const ctx = view.ctx;
    const w = view.w;
    const h = view.h;
    if (w <= 0 || h <= 0) return;
    ctx.clearRect(0, 0, w, h);
    const gap = Math.max(2, w * 0.012);
    const cw = (w - gap * (EQ_COLS - 1)) / EQ_COLS;
    const rowH = h / EQ_ROWS;
    const radius = Math.max(1, Math.min(cw, rowH) * 0.3);
    for (let c = 0; c < EQ_COLS; c++) {
      const x = c * (cw + gap) + cw / 2;
      const level = columnLevel(shownBands, c);
      const litF = level * EQ_ROWS;
      const lit = Math.floor(litF);
      const peak = columnLevel(peaks, c);
      const peakRow = Math.min(EQ_ROWS - 1, Math.floor(peak * EQ_ROWS));
      for (let r = 0; r < EQ_ROWS; r++) {
        const y = h - (r + 0.5) * rowH;
        ctx.beginPath();
        ctx.arc(x, y, radius, 0, Math.PI * 2);
        if (r < lit) {
          ctx.fillStyle = DARK.aqua;
          ctx.globalAlpha = 1;
        } else if (r === lit && litF - lit > 0.05) {
          ctx.fillStyle = DARK.aqua;
          ctx.globalAlpha = 0.15 + 0.75 * (litF - lit);
        } else {
          ctx.fillStyle = DARK.line;
          ctx.globalAlpha = 1;
        }
        ctx.fill();
        if (peak > 0.03 && r === peakRow && peakRow >= lit) {
          ctx.beginPath();
          ctx.arc(x, y, radius, 0, Math.PI * 2);
          ctx.fillStyle = DARK.phos;
          ctx.globalAlpha = 0.8;
          ctx.fill();
        }
      }
    }
    ctx.globalAlpha = 1;
  }

  function drawScope() {
    if (!scopeCanvas || scopeCanvas.isConnected === false) return;
    const view = prepCanvas(scopeCanvas);
    const ctx = view.ctx;
    const w = view.w;
    const h = view.h;
    if (w <= 0 || h <= 0) return;
    ctx.clearRect(0, 0, w, h);
    const mid = h * 0.5;
    ctx.save();
    ctx.shadowColor = "rgba(127, 224, 208, 0.8)";
    ctx.shadowBlur = Math.max(3, h * 0.08);
    ctx.strokeStyle = DARK.phos;
    ctx.lineWidth = Math.max(1.5, h * 0.028);
    ctx.lineJoin = "round";
    ctx.beginPath();
    const n = shownWave.length;
    for (let i = 0; i < n; i++) {
      const x = (i / (n - 1)) * w;
      const y = mid - shownWave[i] * h * 0.38;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
    ctx.restore();
  }

  let clockTickAt = 0;
  function frame(now) {
    if (!alive) return;
    stepSmoothing();
    drawEq();
    drawScope();
    if (!clockTickAt || now - clockTickAt > 250) {
      clockTickAt = now;
      tickClock();
    }
    if (!alive) return;
    raf = requestAnimationFrame(frame);
  }

  window.DISCPLAY_PACK = { mount: mount, unmount: unmount, render: render };
})();
