/* Broadway pack. The host runs this file only while the pack is the active theme.
   mount(root, live) builds the billboard. render(state) shows the song.
   unmount() stops the LED animation. live.bands is the host's latest snapshot. */
(function () {
  "use strict";

  const BANDS = 32;
  const LED_STOPS = [
    [0.0, [56, 232, 214]],
    [0.62, [255, 179, 71]],
    [1.0, [255, 77, 109]],
  ];
  const MARKUP = [
    '<div class="bw-viewport">',
    '  <div class="bw-stage">',
    '    <video class="bw-plate bw-clip" src="themes/broadway/life.mp4" poster="themes/broadway/life-poster.jpg" autoplay muted playsinline preload="auto"></video>',
    '    <video class="bw-plate bw-clip" src="themes/broadway/life.mp4" poster="themes/broadway/life-poster.jpg" muted playsinline preload="auto"></video>',
    '    <div class="bw-board bw-upper">',
    '      <div class="bw-bleed"></div>',
    '      <div class="bw-square">',
    '        <img class="bw-cover js-cover" alt="" hidden />',
    '        <div class="bw-standby js-placeholder">',
    '          <span class="bw-standby-name">DISCPLAY</span>',
    '          <span class="bw-standby-rule"></span>',
    '          <span class="bw-standby-sub">WAITING FOR MUSIC</span>',
    "        </div>",
    '        <div class="bw-fallback" hidden>',
    '          <img class="bw-cover bw-fallback-photo" src="themes/broadway/broadway_fallback_cover.jpg" alt="" />',
    '          <div class="bw-fallback-builtin" hidden>',
    '            <svg viewBox="0 0 400 400" preserveAspectRatio="xMidYMid slice" aria-hidden="true">',
    "              <defs>",
    '                <radialGradient id="fbBg" cx="50%" cy="45%" r="70%">',
    '                  <stop offset="0" stop-color="#1b2230"/>',
    '                  <stop offset="1" stop-color="#05070a"/>',
    "                </radialGradient>",
    '                <radialGradient id="fbLabel" cx="50%" cy="50%" r="50%">',
    '                  <stop offset="0" stop-color="#ffd08a"/>',
    '                  <stop offset="1" stop-color="#ffb347"/>',
    "                </radialGradient>",
    "              </defs>",
    '              <rect width="400" height="400" fill="url(#fbBg)"/>',
    '              <g fill="none" stroke="#2a3444" stroke-width="1.2">',
    '                <circle cx="200" cy="186" r="150"/>',
    '                <circle cx="200" cy="186" r="132"/>',
    '                <circle cx="200" cy="186" r="114"/>',
    '                <circle cx="200" cy="186" r="96"/>',
    "              </g>",
    '              <circle cx="200" cy="186" r="62" fill="url(#fbLabel)"/>',
    '              <circle cx="200" cy="186" r="7" fill="#0b0d10"/>',
    '              <text x="200" y="176" text-anchor="middle" font-family="Consolas, monospace" font-size="20" font-weight="700" letter-spacing="5" fill="#1a1208">ON AIR</text>',
    '              <text x="200" y="206" text-anchor="middle" font-family="Consolas, monospace" font-size="12" letter-spacing="3" fill="#3a2a12">NOW PLAYING</text>',
    '              <text x="200" y="372" text-anchor="middle" font-family="Consolas, monospace" font-size="22" font-weight="700" letter-spacing="10" fill="#38e8d6">DISCPLAY</text>',
    "            </svg>",
    "          </div>",
    "        </div>",
    '        <div class="bw-led"></div>',
    '        <div class="bw-sheen"></div>',
    "      </div>",
    '      <div class="bw-bezel"></div>',
    "    </div>",
    '    <div class="bw-board bw-lower">',
    '      <div class="bw-readout">',
    '        <div class="bw-text">',
    '          <div class="bw-title js-title">Waiting for music</div>',
    '          <div class="bw-sub">&nbsp;</div>',
    "        </div>",
    '        <div class="bw-side">',
    '          <div class="bw-badge">STANDBY</div>',
    '          <div class="bw-status js-status">Idle</div>',
    "        </div>",
    "      </div>",
    '      <div class="bw-eq"><canvas id="bw-viz"></canvas></div>',
    '      <div class="bw-led"></div>',
    '      <div class="bw-bezel"></div>',
    "    </div>",
    "  </div>",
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
  let ledPalette = [];
  let plate = null;
  const shownBands = new Array(BANDS).fill(0);
  const peaks = new Array(BANDS).fill(0);

  function q(sel) { return root ? root.querySelector(sel) : null; }
  function qa(sel) { return root ? Array.from(root.querySelectorAll(sel)) : []; }
  function setText(sel, text) { for (const el of qa(sel)) el.textContent = text; }

  // life2.mp4 already loops. Play every frame of the stream copy. Two elements
  // are only there so the clip never reaches `ended`, which paints black.
  // The hidden copy waits on frame 0. It is shown on the final frame, which
  // is the loop point, and not a moment sooner.
  const LAST = 1 / 24;

  function bindPlate() {
    const clips = qa(".bw-clip");
    plate = { clips: clips, front: 0, arming: false, ready: false, sawSeek: false, armTicks: 0, armWait: 0 };
    for (const clip of clips) {
      clip.muted = true;
      clip.defaultMuted = true;
      clip.volume = 0;
      clip.playsInline = true;
      clip.loop = false;
    }
    const first = clips[0];
    if (!first) return;
    const start = () => { first.play().catch(function () {}); };
    if (first.readyState >= 2) start();
    else first.addEventListener("canplay", start);
  }

  function markSeek() {
    if (!plate) return;
    plate.sawSeek = true;
    plate.armTicks = 0;
  }

  function armBack() {
    if (!plate || plate.arming || plate.ready || plate.sawSeek) return;
    const back = plate.clips[1 - plate.front];
    if (!back) return;
    plate.arming = true;
    plate.armWait = 0;
    back.style.opacity = "0";
    back.pause();
    const seek = () => {
      if (back.readyState >= 2 && back.currentTime < 0.04) {
        plate.arming = false;
        markSeek();
        return;
      }
      const onSeeked = () => {
        back.removeEventListener("seeked", onSeeked);
        plate.arming = false;
        markSeek();
      };
      back.addEventListener("seeked", onSeeked);
      try {
        back.currentTime = 0;
      } catch (e) {
        back.removeEventListener("seeked", onSeeked);
        plate.arming = false;
      }
    };
    if (back.readyState >= 1) seek();
    else back.addEventListener("loadeddata", function onLoad() {
      back.removeEventListener("loadeddata", onLoad);
      seek();
    });
  }

  function swapPlate() {
    const front = plate.clips[plate.front];
    const back = plate.clips[1 - plate.front];
    back.style.opacity = "1";
    front.style.opacity = "0";
    back.play().catch(function () {});
    front.pause();
    plate.front = 1 - plate.front;
    plate.ready = false;
    plate.arming = false;
    plate.sawSeek = false;
    plate.armTicks = 0;
    plate.armWait = 0;
  }

  function stepPlate() {
    if (!plate) return;
    const front = plate.clips[plate.front];
    const back = plate.clips[1 - plate.front];
    if (!front || !back || !front.duration || !isFinite(front.duration)) return;
    const remain = front.duration - front.currentTime;
    if (front.currentTime > 0.4 && remain < 1.5) armBack();
    if (plate.arming) {
      plate.armWait += 1;
      if (plate.armWait > 45) {
        plate.arming = false;
        plate.armWait = 0;
      }
    }
    if (plate.sawSeek && !plate.ready) {
      plate.armTicks += 1;
      if (plate.armTicks >= 3) plate.ready = true;
    }
    const onLast = remain <= LAST || front.ended;
    if (!onLast) return;
    if (!plate.ready) {
      if (!front.ended && !front.paused) front.pause();
      return;
    }
    swapPlate();
  }

  function mount(stage, snapshot) {
    live = snapshot;
    alive = true;
    shownTrackKey = null;
    fallbackShown = false;
    fallbackMissing = false;
    stage.innerHTML = MARKUP;
    root = stage;
    bindPlate();
    canvas = q("#bw-viz");
    const img = q(".bw-fallback-photo");
    const builtin = q(".bw-fallback-builtin");
    if (img) {
      const fail = () => {
        fallbackMissing = true;
        img.hidden = true;
        if (builtin) builtin.hidden = false;
      };
      img.addEventListener("error", fail);
      if (img.complete && img.naturalWidth === 0) fail();
    }
    const cover = q(".js-cover");
    if (cover) {
      cover.addEventListener("load", () => {
        const upper = q(".bw-upper");
        const col = dominantColor(cover);
        if (col && upper) upper.style.setProperty("--bw-glow", col);
      });
    }
    raf = requestAnimationFrame(frame);
  }

  function unmount() {
    alive = false;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    for (const clip of qa(".bw-clip")) clip.pause();
    canvas = null;
    plate = null;
    root = null;
    live = null;
    shownTrackKey = null;
    fallbackShown = false;
    ledPalette = [];
  }

  function dominantColor(img) {
    try {
      const c = document.createElement("canvas");
      c.width = 16;
      c.height = 16;
      const ctx = c.getContext("2d");
      ctx.drawImage(img, 0, 0, 16, 16);
      const d = ctx.getImageData(0, 0, 16, 16).data;
      let r = 0;
      let g = 0;
      let b = 0;
      let n = 0;
      for (let i = 0; i < d.length; i += 4) {
        r += d[i];
        g += d[i + 1];
        b += d[i + 2];
        n++;
      }
      return "rgb(" + Math.round(r / n) + "," + Math.round(g / n) + "," + Math.round(b / n) + ")";
    } catch (e) {
      return null;
    }
  }

  function showFallback(on) {
    fallbackShown = on;
    const box = q(".bw-fallback");
    if (box) box.hidden = !on;
    if (!on) return;
    for (const img of qa(".js-cover")) img.hidden = true;
    for (const ph of qa(".js-placeholder")) ph.hidden = true;
    const photo = q(".bw-fallback-photo");
    const upper = q(".bw-upper");
    const bleed = q(".bw-bleed");
    if (photo && !fallbackMissing && upper && bleed) {
      upper.classList.add("has-art");
      bleed.style.backgroundImage = 'url("' + photo.getAttribute("src") + '")';
    }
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
    const upper = q(".bw-upper");
    const bleed = q(".bw-bleed");
    if (!upper || !bleed) return;
    if (artwork) {
      upper.classList.add("has-art");
      bleed.style.backgroundImage = 'url("' + artwork + '")';
    } else {
      upper.classList.remove("has-art");
      bleed.style.backgroundImage = "";
    }
  }

  function showStandby() {
    shownTrackKey = null;
    showFallback(false);
    setText(".js-title", "Waiting for music");
    setText(".js-artist", "\u00a0");
    setText(".js-meta", "\u00a0");
    const sub = q(".bw-sub");
    if (sub) sub.textContent = "\u00a0";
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
    const sub = q(".bw-sub");
    if (sub) sub.textContent = "Unidentified track \u2014 press Space to retry";
  }

  function showTrack(track) {
    const key = track.key || ((track.artist || "") + "|" + (track.title || ""));
    if (key === shownTrackKey) return;
    shownTrackKey = key;
    setText(".js-title", track.title || "Unknown title");
    setText(".js-artist", track.artist || "");
    setText(".js-meta", [track.album, track.year, track.genre].filter(Boolean).join("  \u00b7  ") || " ");
    const sub = q(".bw-sub");
    if (sub) sub.textContent = [track.artist, track.album].filter(Boolean).join("  \u00b7  ") || "\u00a0";
    setCovers(track.artwork || "");
    showFallback(false);
  }

  function updateBadge(state) {
    const badge = q(".bw-badge");
    if (!badge) return;
    let text = "STANDBY";
    if (state.identifying) text = "IDENTIFYING\u2026";
    else if (state.no_match && !state.track) text = state.listening ? "LIVE \u00b7 NO MATCH" : "NO MATCH";
    else if (state.listening) text = "MIC IN \u00b7 LIVE";
    badge.textContent = text;
    badge.classList.toggle("is-busy", !!state.identifying);
  }

  function render(state) {
    if (!root || !state) return;
    const rawStatus = String(state.status || "");
    setText(".js-status", /^error\b|failed|rate.?limit|https?:|exception|timeout|traceback/i.test(rawStatus) ? "" : rawStatus);
    if (state.no_match && !state.track) showNoMatch();
    else if (state.track) showTrack(state.track);
    else if (shownTrackKey === "__nomatch__") showStandby();
    else if (!state.track && shownTrackKey !== null && !state.listening) showStandby();
    updateBadge(state);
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

  function ledColor(t) {
    t = Math.max(0, Math.min(1, t));
    for (let s = 1; s < LED_STOPS.length; s++) {
      const stop = LED_STOPS[s];
      const t1 = stop[0];
      const c1 = stop[1];
      if (t <= t1) {
        const prev = LED_STOPS[s - 1];
        const t0 = prev[0];
        const c0 = prev[1];
        const k = (t - t0) / (t1 - t0);
        const r = Math.round(c0[0] + (c1[0] - c0[0]) * k);
        const g = Math.round(c0[1] + (c1[1] - c0[1]) * k);
        const b = Math.round(c0[2] + (c1[2] - c0[2]) * k);
        return "rgb(" + r + "," + g + "," + b + ")";
      }
    }
    return "rgb(255,77,109)";
  }

  function ledPaletteFor(rows) {
    if (ledPalette.length !== rows) {
      ledPalette = [];
      for (let r = 0; r < rows; r++) ledPalette.push(ledColor(rows > 1 ? r / (rows - 1) : 0));
    }
    return ledPalette;
  }

  function stepSmoothing() {
    const bands = (live && live.bands) || [];
    for (let i = 0; i < BANDS; i++) {
      const target = bands[i] || 0;
      shownBands[i] += (target - shownBands[i]) * 0.35;
      peaks[i] = Math.max(shownBands[i], peaks[i] - 0.006);
    }
  }

  function draw() {
    if (!canvas || canvas.isConnected === false) return;
    const view = prepCanvas(canvas);
    const ctx = view.ctx;
    const w = view.w;
    const h = view.h;
    ctx.clearRect(0, 0, w, h);
    if (w < 4 || h < 4) return;
    const gap = Math.max(2, w * 0.009);
    const bw = (w - gap * (BANDS - 1)) / BANDS;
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
          ctx.shadowBlur = 0;
          ctx.globalAlpha = 0.10 + 0.8 * (litF - lit);
          ctx.fillStyle = col;
          ctx.fillRect(x, y, bw, segH);
        } else {
          ctx.shadowBlur = 0;
          ctx.globalAlpha = 0.09;
          ctx.fillStyle = col;
          ctx.fillRect(x, y, bw, segH);
        }
      }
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

  function frame(now) {
    if (!alive) return;
    stepSmoothing();
    draw();
    stepPlate();
    if (!alive) return;
    raf = requestAnimationFrame(frame);
  }

  window.DISCPLAY_PACK = { mount: mount, unmount: unmount, render: render };
})();
