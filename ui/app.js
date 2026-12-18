/* DiscPlay UI logic: talks to the Python API exposed by pywebview. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const els = {
    status: $("status"), title: $("title"), artist: $("artist"), meta: $("meta"),
    cover: $("cover"), placeholder: $("cover-placeholder"),
    listen: $("btn-listen"), identify: $("btn-identify"), auto: $("chk-auto"), device: $("device"),
    min: $("btn-min"), full: $("btn-full"), close: $("btn-close"), canvas: $("viz"),
  };

  let api = null;
  let listening = false;
  let shownTrackKey = null;

  // ---- visualizer state (smoothed toward the latest Python values) ----
  const BANDS = 32;
  let targetBands = new Array(BANDS).fill(0);
  let shownBands = new Array(BANDS).fill(0);
  let peaks = new Array(BANDS).fill(0);
  let targetWave = new Array(128).fill(0);
  let shownWave = new Array(128).fill(0);

  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  function resizeCanvas() {
    const c = els.canvas;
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

  function draw() {
    const { ctx, w, h } = resizeCanvas();
    ctx.clearRect(0, 0, w, h);

    for (let i = 0; i < BANDS; i++) {
      shownBands[i] += (targetBands[i] - shownBands[i]) * 0.35;
      peaks[i] = Math.max(shownBands[i], peaks[i] - 0.006);
    }
    for (let i = 0; i < shownWave.length; i++) {
      shownWave[i] += ((targetWave[i] || 0) - shownWave[i]) * 0.4;
    }

    const accent = css("--accent") || "#d98c3f";
    const soft = css("--accent-soft") || "#8c5a2b";
    const ink = css("--ink") || "#f1e2c8";

    // frequency bars (bottom-aligned, warm gradient)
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
      // peak caps
      const py = h - Math.max(2, peaks[i] * maxH) - 3;
      ctx.globalAlpha = 0.7;
      ctx.fillStyle = ink;
      ctx.fillRect(x, py, bw, 1.5);
      ctx.fillStyle = grad;
    }
    ctx.globalAlpha = 1;

    // waveform line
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

  function renderTrack(track) {
    if (!track) return;
    const key = track.key || (track.artist + "|" + track.title);
    if (key === shownTrackKey) return;
    shownTrackKey = key;
    els.title.textContent = track.title || "Unknown title";
    els.artist.textContent = track.artist || "";
    const meta = [track.album, track.year, track.genre].filter(Boolean).join("  ·  ");
    els.meta.textContent = meta || " ";
    if (track.artwork) {
      els.cover.src = track.artwork;
      els.cover.hidden = false;
      els.placeholder.hidden = true;
    } else {
      els.cover.hidden = true;
      els.placeholder.hidden = false;
    }
  }

  async function pollState() {
    if (!api) return;
    try {
      const st = await api.get_state();
      listening = !!st.listening;
      els.listen.textContent = listening ? "Stop" : "Listen";
      els.listen.classList.toggle("is-on", listening);
      els.identify.disabled = !listening || !!st.identifying;
      els.status.textContent = st.status || "";
      els.auto.checked = !!st.auto;
      renderTrack(st.track);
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

  function wire() {
    els.listen.addEventListener("click", async () => {
      if (listening) await api.stop_listening();
      else {
        const r = await api.start_listening(selectedDevice());
        if (r && !r.ok) els.status.textContent = "Audio error: " + r.error;
      }
      pollState();
    });
    els.device.addEventListener("change", async () => {
      if (listening) await api.start_listening(selectedDevice());
    });
    els.identify.addEventListener("click", async () => {
      const r = await api.identify_now();
      if (r && !r.ok) els.status.textContent = r.error;
      pollState();
    });
    els.auto.addEventListener("change", () => api.set_auto_identify(els.auto.checked));
    els.min.addEventListener("click", () => api.minimize_window());
    els.full.addEventListener("click", () => api.toggle_fullscreen());
    els.close.addEventListener("click", () => api.close_window());
    window.addEventListener("keydown", (e) => {
      if (e.key === "F11") api.toggle_fullscreen();
      if (e.key === " " && e.target === document.body) { e.preventDefault(); els.identify.click(); }
    });
  }

  async function init() {
    api = window.pywebview.api;
    wire();
    await loadDevices();
    await pollState();
    setInterval(pollSpectrum, 33); // ~30 Hz updates from Python; canvas interpolates at 60 fps
    setInterval(pollState, 500);
  }

  window.addEventListener("pywebviewready", init);
  requestAnimationFrame(draw);
})();
