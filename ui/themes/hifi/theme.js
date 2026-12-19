/* Hi-Fi pack. The host runs this file only while the pack is the active theme.
   mount(root, live) builds the page. render(state) shows the song.
   unmount() stops the animation. live.bands and live.wave are the host's latest snapshot. */
(function () {
  "use strict";

  const BANDS = 32;
  const WAVE = 128;
  const MARKUP = [
    '<div class="app">',
    '  <main class="stage">',
    '    <section class="cover-col">',
    '      <div class="cover-frame">',
    '        <img class="js-cover" alt="" hidden />',
    '        <div class="cover-placeholder js-placeholder">',
    '          <div class="placeholder-disc"></div>',
    '          <span>No record yet</span>',
    '        </div>',
    '        <div class="fallback-art" hidden>',
    '          <img class="fallback-img" src="themes/broadway/broadway_fallback_cover.jpg" alt="" />',
    '          <div class="fallback-builtin" hidden>',
    '            <div class="placeholder-disc"></div>',
    '            <span class="fallback-onair">ON AIR</span>',
    '            <span>Now Playing</span>',
    '          </div>',
    '        </div>',
    '      </div>',
    '    </section>',
    '    <section class="info-col">',
    '      <p class="eyebrow js-status">Idle</p>',
    '      <h1 class="title js-title">Waiting for music</h1>',
    '      <p class="artist js-artist">&nbsp;</p>',
    '      <p class="meta js-meta">&nbsp;</p>',
    '      <div class="ctrl-slot" data-slot="controls"></div>',
    '    </section>',
    '  </main>',
    '  <footer class="viz"><canvas id="viz"></canvas></footer>',
    "</div>",
  ].join("\n");

  let root = null;
  let live = null;
  let alive = false;
  let raf = 0;
  let canvas = null;
  let shownTrackKey = null;
  let fallbackShown = false;
  let fallbackMissing = false;
  const shownBands = new Array(BANDS).fill(0);
  const peaks = new Array(BANDS).fill(0);
  const shownWave = new Array(WAVE).fill(0);

  function q(sel) { return root ? root.querySelector(sel) : null; }
  function qa(sel) { return root ? Array.from(root.querySelectorAll(sel)) : []; }
  function setText(sel, text) { for (const el of qa(sel)) el.textContent = text; }
  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

  function mount(stage, snapshot) {
    live = snapshot;
    alive = true;
    shownTrackKey = null;
    fallbackShown = false;
    stage.innerHTML = MARKUP;
    root = stage;
    canvas = q("#viz");
    const img = q(".fallback-img");
    const builtin = q(".fallback-builtin");
    if (img) {
      const fail = () => {
        fallbackMissing = true;
        img.hidden = true;
        if (builtin) builtin.hidden = false;
      };
      img.addEventListener("error", fail);
      if (img.complete && img.naturalWidth === 0) fail();
    }
    raf = requestAnimationFrame(frame);
  }

  function unmount() {
    alive = false;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    canvas = null;
    root = null;
    live = null;
    shownTrackKey = null;
    fallbackShown = false;
  }

  function showFallback(on) {
    fallbackShown = on;
    const box = q(".fallback-art");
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

  function showStandby() {
    shownTrackKey = null;
    showFallback(false);
    setText(".js-title", "Waiting for music");
    setText(".js-artist", "\u00a0");
    setText(".js-meta", "\u00a0");
    setCovers("");
  }

  function showNoMatch() {
    if (shownTrackKey === "__nomatch__") return;
    shownTrackKey = "__nomatch__";
    setCovers("");
    showFallback(true);
    setText(".js-title", "Now Playing");
    setText(".js-artist", "Unidentified track");
    setText(".js-meta", "Press Space to retry");
  }

  function showTrack(track) {
    const key = track.key || ((track.artist || "") + "|" + (track.title || ""));
    if (key === shownTrackKey) return;
    shownTrackKey = key;
    setText(".js-title", track.title || "Unknown title");
    setText(".js-artist", track.artist || "");
    setText(".js-meta", [track.album, track.year, track.genre].filter(Boolean).join("  \u00b7  ") || " ");
    setCovers(track.artwork || "");
    showFallback(false);
  }

  function render(state) {
    if (!root || !state) return;
    setText(".js-status", state.status || "");
    if (state.no_match && !state.track) showNoMatch();
    else if (state.track) showTrack(state.track);
    else if (shownTrackKey === "__nomatch__") showStandby();
    else if (!state.track && shownTrackKey !== null && !state.listening) showStandby();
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

  function draw() {
    if (!canvas || canvas.isConnected === false) return;
    const view = prepCanvas(canvas);
    const ctx = view.ctx;
    const w = view.w;
    const h = view.h;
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
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = ink;
    ctx.globalAlpha = 0.55;
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.globalAlpha = 1;
  }

  function frame() {
    if (!alive) return;
    stepSmoothing();
    draw();
    if (!alive) return;
    raf = requestAnimationFrame(frame);
  }

  window.DISCPLAY_PACK = { mount: mount, unmount: unmount, render: render };
})();
