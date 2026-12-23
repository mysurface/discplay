/* Vinyl Wall pack - Chanelle Moon's "DiscPlay · Vinyl Wall Theme" design.
   A living wall of vinyl built from the album covers DiscPlay saves in cache/.

   Host contract (DiscPlay v1.0.0, ui/app.js):
     mount(stage, live)  build the wall into #stage; live.bands holds the audio spectrum
     render(state)       song, artwork, and listening state (polled every 500 ms)
     onConfig(cfg)       Theme Settings saved from the tray (finish, cache folder, order)
     unmount()           stop timers and animation

   Covers come from Python's read-only localhost image server (list_theme_images),
   so this pack needs no change to DiscPlay.exe. Problems reading the folder are
   never shown on screen: the wall simply shows its empty archival state. */
(function () {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const SANS = "'Segoe UI', 'Inter', system-ui, -apple-system, sans-serif";
  const SERIF = "Georgia, 'Times New Roman', serif";

  // ---------- geometry (stage 1600 x 900) ----------
  const W = 1600;
  const H = 900;
  const ROWS = 5;
  const COLS = 9;
  const CAPACITY = ROWS * COLS; // 45 wall slots (the Now Playing record is pulled off the wall)
  const WS = 76;
  const PITCH_X = 86;
  const PITCH_Y = 160;
  const WALL_X0 = 790;
  const ROW_TOP0 = 30;
  const LEDGE_H = 9;
  const WALL_CX = WALL_X0 + ((COLS - 1) * PITCH_X + WS) / 2;
  const HERO_S = 184;
  const HERO_X = 444;
  const HERO_Y = 214;
  const HERO_R = 90;
  const HERO_CY = HERO_Y + HERO_S / 2;
  const HERO_LEDGE_Y = HERO_Y + HERO_S + 6;
  const HERO_CX = HERO_X + HERO_S; // LP centre on the sleeve's right edge: half pulled out
  const RESCAN_MS = 60000;
  const TEXT_MAX_W = 326; // hero text must stay clear of the wall (wall starts at x 768)

  const FINISHES = {
    walnut: {
      wallTop: "#1C1917", wallBottom: "#131110", wallNoise: 0.16, slats: false,
      ledgeTop: "#7A5336", ledgeFace: "#553722", ledgeEdge: "#3A2416", ledgeGrain: "#8E6543",
      text: "#F1E8DA", muted: "#A89C8C", line: "#6B5E50",
      plaque: "#B8924F", plaqueText: "#2A1F10", plaqueEdge: "#E3C98A",
      light: "#FFD9A0", lightOpacity: 0.2, shadow: 0.55, accent: "#D9B36A",
    },
    oak: {
      wallTop: "#EEE8DF", wallBottom: "#E2DBD0", wallNoise: 0.1, slats: false,
      ledgeTop: "#E2C79F", ledgeFace: "#C9A87C", ledgeEdge: "#A8875C", ledgeGrain: "#F0DCBB",
      text: "#2A2622", muted: "#766C60", line: "#B5AA9B",
      plaque: "#1E1D1B", plaqueText: "#EFE8DC", plaqueEdge: "#3A3834",
      light: "#FFF8EA", lightOpacity: 0.55, shadow: 0.28, accent: "#8A5A2B",
    },
    slate: {
      wallTop: "#161A20", wallBottom: "#101318", wallNoise: 0.1, slats: true,
      ledgeTop: "#4A515B", ledgeFace: "#2E343C", ledgeEdge: "#1C2026", ledgeGrain: "#626A75",
      text: "#E8EBEF", muted: "#8E97A3", line: "#4B535E",
      plaque: "#2A2F36", plaqueText: "#E0C48A", plaqueEdge: "#565E69",
      light: "#FFC98A", lightOpacity: 0.16, shadow: 0.6, accent: "#E0B874",
    },
  };

  const DEFAULTS = { finish: "walnut", cache_folder: "", order: "recent" };

  // ---------- state ----------
  let stage = null;
  let live = null;
  let root = null;
  let svg = null;
  let mounted = false;
  let cfg = Object.assign({}, DEFAULTS);
  let finish = FINISHES.walnut;
  let lastState = null;

  let cacheItems = [];      // [{name, url, mtime}] from the album-art folder
  let cacheFolderUsed = "";
  let scanSeq = 0;
  let rescanTimer = null;
  let seen = [];            // art URLs of tracks identified while this theme is open, newest first
  const RECENT_KEY = "discplay.vinylwall.recent";
  let recentNames = [];     // cached filenames played in this theme, newest first (persisted in localStorage)

  function loadRecentNames() {
    try {
      const raw = localStorage.getItem(RECENT_KEY);
      const arr = raw ? JSON.parse(raw) : [];
      recentNames = Array.isArray(arr) ? arr.filter((x) => typeof x === "string").slice(0, 200) : [];
    } catch (e) { recentNames = []; }
  }

  function recordRecentName(name) {
    if (!name) return;
    if (recentNames[0] === name) return;
    recentNames = [name].concat(recentNames.filter((x) => x !== name)).slice(0, 200);
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(recentNames)); } catch (e) {}
  }
  let lastTrackKey = null;
  let trackSince = 0;       // performance.now() when the current track first appeared
  let trackOffset = 0;      // seconds into the song when it was identified
  let pickedKey = null;     // wall sleeve clicked onto the stand (null = follow the live track)
  let pickedForTrack = null;
  let shuffleSeed = Math.floor(Math.random() * 1e9);
  let wallSig = "";
  let heroSig = "";
  let heroArtSig = "";
  let raf = 0;
  const fpCache = new Map(); // url -> fingerprint promise

  const els = {};

  const api = () => (window.pywebview && window.pywebview.api) || null;

  function rnd(seed) {
    const x = Math.sin(seed * 127.1 + 311.7) * 43758.5453;
    return x - Math.floor(x);
  }

  function fmtTime(sec) {
    const s = Math.max(0, Math.floor(sec));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return m + ":" + (r < 10 ? "0" : "") + r;
  }

  function normalizeConfig(c) {
    const out = Object.assign({}, DEFAULTS, c || {});
    out.finish = FINISHES[out.finish] ? out.finish : "walnut";
    out.cache_folder = String(out.cache_folder || "").trim().replace(/^"|"$/g, "");
    out.order = out.order === "shuffle" ? "shuffle" : "recent";
    return out;
  }

  // ---------- SVG helpers ----------
  function s(tag, attrs, parent) {
    const e = document.createElementNS(NS, tag);
    if (attrs) for (const k in attrs) e.setAttribute(k, String(attrs[k]));
    if (parent) parent.appendChild(e);
    return e;
  }
  function clear(node) { while (node && node.firstChild) node.removeChild(node.firstChild); }

  let measureCtx = null;
  function fitText(el, text, maxW, baseSize, minSize) {
    text = String(text || "");
    if (!measureCtx) measureCtx = document.createElement("canvas").getContext("2d");
    const family = el.getAttribute("font-family") || SANS;
    const style = el.getAttribute("font-style") || "normal";
    let size = baseSize;
    measureCtx.font = style + " " + size + "px " + family;
    while (size > minSize && measureCtx.measureText(text).width > maxW) {
      size -= 1;
      measureCtx.font = style + " " + size + "px " + family;
    }
    if (measureCtx.measureText(text).width > maxW) {
      let t = text;
      while (t.length > 1 && measureCtx.measureText(t + "\u2026").width > maxW) t = t.slice(0, -1);
      text = t.replace(/\s+$/, "") + "\u2026";
    }
    el.setAttribute("font-size", String(size));
    el.textContent = text;
  }

  // ---------- fingerprints (match the live cover to its cached file) ----------
  function fingerprint(url, cors) {
    if (!url) return Promise.resolve(null);
    if (fpCache.has(url)) return fpCache.get(url);
    const p = new Promise((resolve) => {
      const img = new Image();
      if (cors) img.crossOrigin = "anonymous";
      img.onload = () => {
        try {
          const c = document.createElement("canvas");
          c.width = 12; c.height = 12;
          const g = c.getContext("2d", { willReadFrequently: true });
          g.drawImage(img, 0, 0, 12, 12);
          const d = g.getImageData(0, 0, 12, 12).data;
          let out = "";
          for (let i = 0; i < d.length; i += 4) {
            out += String.fromCharCode(d[i] >> 2, d[i + 1] >> 2, d[i + 2] >> 2);
          }
          resolve(btoa(out));
        } catch (e) { resolve(null); }
      };
      img.onerror = () => resolve(null);
      img.src = url;
    });
    fpCache.set(url, p);
    return p;
  }

  function fpDistance(a, b) {
    if (!a || !b || a.length !== b.length) return Infinity;
    let sum = 0;
    for (let i = 0; i < a.length; i++) sum += Math.abs(a.charCodeAt(i) - b.charCodeAt(i));
    return sum / a.length;
  }

  // ---------- reading the album-art folder ----------
  function appDirFromLocation() {
    try {
      let p = decodeURIComponent(window.location.pathname || "");
      p = p.replace(/\\/g, "/");
      const i = p.toLowerCase().lastIndexOf("/ui/");
      if (i < 0) return "";
      let dir = p.slice(0, i);
      if (/^\/[A-Za-z]:/.test(dir)) dir = dir.slice(1); // /C:/... -> C:/...
      return dir;
    } catch (e) { return ""; }
  }

  function fileUrlFor(folder, name) {
    let f = String(folder || "").replace(/\\/g, "/").replace(/\/+$/, "");
    if (/^[A-Za-z]:/.test(f)) f = "/" + f;
    const parts = (f + "/" + name).split("/").map((seg, i) => (i === 0 && seg === "" ? "" : encodeURIComponent(seg)));
    return "file://" + parts.join("/");
  }

  async function readMtime(folder, name) {
    // Works when the page may read its own folder's files; otherwise 0 (unknown).
    try {
      const r = await fetch(fileUrlFor(folder, name), { method: "GET", cache: "no-store" });
      const lm = r.headers.get("Last-Modified");
      if (lm) { const t = Date.parse(lm); if (isFinite(t)) return t; }
      const blob = await r.blob();
      return blob && blob.lastModified ? 0 : 0;
    } catch (e) { return 0; }
  }

  async function listFolder(a, folder) {
    try {
      const res = await a.list_theme_images(folder, false, "both");
      return res || null;
    } catch (e) { return null; }
  }

  async function scanCache() {
    const seq = ++scanSeq;
    const a = api();
    if (!a || !a.list_theme_images) return;
    let res = null;
    let folder = "";
    if (cfg.cache_folder) {
      folder = cfg.cache_folder;
      res = await listFolder(a, folder);
    } else {
      folder = "cache";
      res = await listFolder(a, "cache");
      if (!res || !res.ok) {
        const dir = appDirFromLocation();
        if (dir) {
          const abs = dir + (/^[A-Za-z]:/.test(dir) ? "\\" : "/") + "cache";
          const r2 = await listFolder(a, abs);
          if (r2 && r2.ok) { res = r2; folder = abs; }
        }
      }
    }
    if (!mounted || seq !== scanSeq) return;
    const list = (res && res.ok && Array.isArray(res.items)) ? res.items : [];
    const prevByName = new Map(cacheItems.map((it) => [it.name, it]));
    const next = [];
    for (const it of list) {
      if (!it || !it.url || !it.name) continue;
      const prev = prevByName.get(it.name);
      const mt = Number(it.mtime) || (prev ? prev.mtime : 0);
      next.push({ name: String(it.name), url: String(it.url), mtime: mt, fp: prev ? prev.fp : undefined });
    }
    if (!mounted || seq !== scanSeq) return;
    await Promise.all(next.map(async (it) => {
      if (it.fp === undefined) it.fp = await fingerprint(it.url, true);
    }));
    if (!mounted || seq !== scanSeq) return;
    cacheItems = next;
    cacheFolderUsed = folder;
    update();
  }

  function scheduleRescan() {
    if (rescanTimer) clearInterval(rescanTimer);
    rescanTimer = setInterval(() => { if (mounted) scanCache(); }, RESCAN_MS);
  }

  // ---------- building the wall list ----------
  function hashStr(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }

  function buildCollection() {
    // returns [{key, url, fp, live}] - the whole collection in display order (before the 45 cut)
    const cache = cacheItems.slice();
    const rank = new Map();
    recentNames.forEach((n, idx) => rank.set(n, idx));
    const haveMtime = cache.some((c) => c.mtime > 0);
    cache.sort((a, b) => {
      const ra = rank.has(a.name) ? rank.get(a.name) : 1e9;
      const rb = rank.has(b.name) ? rank.get(b.name) : 1e9;
      if (ra !== rb) return ra - rb;
      if (haveMtime && b.mtime !== a.mtime) return b.mtime - a.mtime;
      return a.name.localeCompare(b.name);
    });
    const used = new Set();
    const front = [];
    for (const art of seen) {
      const fp = art.fp;
      let match = null;
      if (fp) {
        let best = Infinity;
        for (const c of cache) {
          if (used.has(c.name)) continue;
          const d = fpDistance(fp, c.fp);
          if (d < best) { best = d; match = c; }
        }
        if (best > 3) match = null;
      }
      if (match) {
        used.add(match.name);
        recordRecentName(match.name);
        front.push({ key: "c:" + match.name, url: match.url, fp: match.fp });
      } else {
        front.push({ key: "a:" + art.url.slice(-64) + ":" + art.url.length, url: art.url, fp: fp });
      }
    }
    const rest = cache.filter((c) => !used.has(c.name)).map((c) => ({ key: "c:" + c.name, url: c.url, fp: c.fp }));
    let all = front.concat(rest);
    // drop exact duplicate urls
    const seenUrl = new Set();
    all = all.filter((x) => { if (seenUrl.has(x.url)) return false; seenUrl.add(x.url); return true; });
    if (cfg.order === "shuffle") {
      all.sort((a, b) => (hashStr(a.key + ":" + shuffleSeed) - hashStr(b.key + ":" + shuffleSeed)));
    }
    return all;
  }

  // ---------- current track helpers ----------
  function trackOf(st) {
    const t = st && st.track;
    return t && (t.title || t.album || t.artist || t.artwork || t.artwork_url) ? t : null;
  }
  function trackKey(t) {
    if (!t) return "";
    return String(t.key || "") + "|" + String(t.artist || "") + "|" + String(t.title || t.album || "") + "|" + String(t.artwork_url || "");
  }
  function trackArt(t) {
    return (t && (t.artwork || t.artwork_url)) || "";
  }

  async function rememberArt(t) {
    const url = trackArt(t);
    if (!url) return;
    const entry = { url: url, fp: null, key: trackKey(t) };
    seen = [entry].concat(seen.filter((x) => x.url !== url && x.key !== entry.key)).slice(0, 60);
    const cors = /^https?:/i.test(url);
    entry.fp = await fingerprint(url, cors);
    if (!mounted) return;
    wallSig = "";
    update();
  }

  // ---------- static scene ----------
  function buildDefs(defs) {
    const f = finish;
    clear(defs);
    let g = s("linearGradient", { id: "vwWall", x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
    s("stop", { offset: 0, "stop-color": f.wallTop }, g);
    s("stop", { offset: 1, "stop-color": f.wallBottom }, g);
    g = s("linearGradient", { id: "vwCone", x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
    s("stop", { offset: 0, "stop-color": f.light, "stop-opacity": 0.9 }, g);
    s("stop", { offset: 1, "stop-color": f.light, "stop-opacity": 0 }, g);
    g = s("linearGradient", { id: "vwSleeveSheen", x1: 0, y1: 0, x2: 1, y2: 1 }, defs);
    s("stop", { offset: 0, "stop-color": "#FFFFFF", "stop-opacity": 0.16 }, g);
    s("stop", { offset: 0.45, "stop-color": "#FFFFFF", "stop-opacity": 0 }, g);
    s("stop", { offset: 1, "stop-color": "#000000", "stop-opacity": 0.12 }, g);
    const oak = cfg.finish === "oak";
    g = s("radialGradient", { id: "vwDiscHalo", cx: 0.5, cy: 0.5, r: 0.5 }, defs);
    s("stop", { offset: 0.82, "stop-color": oak ? "#000000" : "#E8DCC8", "stop-opacity": oak ? 0.18 : 0.16 }, g);
    s("stop", { offset: 1, "stop-color": oak ? "#000000" : "#E8DCC8", "stop-opacity": 0 }, g);
    g = s("radialGradient", { id: "vwVinylSheen", cx: 0.35, cy: 0.3, r: 0.8 }, defs);
    s("stop", { offset: 0, "stop-color": "#FFFFFF", "stop-opacity": 0.16 }, g);
    s("stop", { offset: 0.5, "stop-color": "#FFFFFF", "stop-opacity": 0.02 }, g);
    s("stop", { offset: 1, "stop-color": "#000000", "stop-opacity": 0.25 }, g);
    g = s("radialGradient", { id: "vwSpot", cx: 0.5, cy: 0.5, r: 0.5 }, defs);
    s("stop", { offset: 0, "stop-color": f.light, "stop-opacity": 0.9 }, g);
    s("stop", { offset: 1, "stop-color": f.light, "stop-opacity": 0 }, g);
    g = s("radialGradient", { id: "vwVignette", cx: 0.55, cy: 0.45, r: 0.8 }, defs);
    s("stop", { offset: 0.6, "stop-color": "#000000", "stop-opacity": 0 }, g);
    s("stop", { offset: 1, "stop-color": "#000000", "stop-opacity": oak ? 0.12 : 0.45 }, g);
    let fl = s("filter", { id: "vwBlur", x: "-20%", y: "-20%", width: "140%", height: "140%" }, defs);
    s("feGaussianBlur", { stdDeviation: 6 }, fl);
    fl = s("filter", { id: "vwNoise", x: 0, y: 0, width: "100%", height: "100%" }, defs);
    s("feTurbulence", { type: "fractalNoise", baseFrequency: 0.8, numOctaves: 2, seed: 4, stitchTiles: "stitch" }, fl);
    s("feColorMatrix", { type: "saturate", values: 0 }, fl);
    const cp = s("clipPath", { id: "vwLabelClip" }, defs);
    s("circle", { cx: 0, cy: 0, r: 33 }, cp);
    const cp2 = s("clipPath", { id: "vwHeroClip" }, defs);
    s("rect", { x: HERO_X, y: HERO_Y, width: HERO_S, height: HERO_S }, cp2);
  }

  // ---------- retro desktop spectrum unit (Chanelle Moon's design; replaces the 14-bar micro EQ) ----------
  const SPEC_X = 444;
  const SPEC_Y = 620; // top of the chrome rod tips
  const SPEC_W = 324;
  const SPEC_H = 178; // rods 620-630, body 629-798
  const SPEC_COLS = 25;
  const SPEC_SEGS = 13;
  const SPEC_MODES = ["Bars", "Peak Hold", "Mirror"];
  const SPEC_AMPS = ["Low", "Normal", "High"];
  const SPEC_AMP_GAIN = [0.62, 1, 1.32];
  const SPEC_COLORS = ["Amber-Red", "VFD Cyan", "Warm Brass"];
  const SPEC_PALETTES = [
    ["#D98245", "#DF5B34", "#E03A3A"],
    ["#38B6C9", "#57D2DC", "#7DF0E8"],
    ["#B58A3E", "#D3AE64", "#F2D28B"],
  ];
  const SPEC_STORE_KEY = "discplay.vinylwall.spectrum";
  const SPEC_FRAME_MS = 1000 / 30;

  const spec = { mode: 0, amp: 1, color: 0, turn: [-40, 0, -40] };
  const specLevels = new Array(SPEC_COLS).fill(0);
  const specPeaks = new Array(SPEC_COLS).fill(0);
  let specStandby = 0;
  let specLastT = 0;
  let specDrawAcc = 0;
  let specSegs = [];   // [col][row] rects, row 0 = bottom
  let specKnobs = [];  // [{tick, title, k}]
  let specDrawn = [];  // last painted state per segment, to skip unchanged writes

  function specLoadPrefs() {
    try {
      const raw = window.localStorage.getItem(SPEC_STORE_KEY);
      if (!raw) return;
      const o = JSON.parse(raw);
      if (!o || typeof o !== "object") return;
      const pick = (v, d) => (Number.isInteger(v) && v >= 0 && v <= 2 ? v : d);
      spec.mode = pick(o.mode, 0);
      spec.amp = pick(o.amp, 1);
      spec.color = pick(o.color, 0);
      if (Array.isArray(o.turn) && o.turn.length === 3 && o.turn.every((v) => typeof v === "number" && isFinite(v))) spec.turn = o.turn.slice();
    } catch (e) { /* storage unavailable: keep defaults */ }
  }
  function specSavePrefs() {
    try {
      window.localStorage.setItem(SPEC_STORE_KEY, JSON.stringify({ mode: spec.mode, amp: spec.amp, color: spec.color, turn: spec.turn }));
    } catch (e) { /* storage unavailable: choices last for this session */ }
  }

  function hexLerp(a, b, t) {
    const pa = [1, 3, 5].map((i) => parseInt(a.slice(i, i + 2), 16));
    const pb = [1, 3, 5].map((i) => parseInt(b.slice(i, i + 2), 16));
    return "#" + pa.map((v, i) => Math.round(v + (pb[i] - v) * t).toString(16).padStart(2, "0")).join("");
  }
  function specSegColor(pal, k) {
    const t = k / (SPEC_SEGS - 1);
    return t < 0.55 ? hexLerp(pal[0], pal[1], t / 0.55) : hexLerp(pal[1], pal[2], (t - 0.55) / 0.45);
  }

  function specGrad(defs, id, x2, y2, stops) {
    const g = s("linearGradient", { id: id, x1: 0, y1: 0, x2: x2, y2: y2 }, defs);
    stops.forEach((st) => s("stop", { offset: st[0], "stop-color": st[1] }, g));
  }

  function specKnobTitle(k) {
    if (k === 0) return "MODES | MENU: " + SPEC_MODES[spec.mode];
    if (k === 1) return "AMPLITUDE: " + SPEC_AMPS[spec.amp];
    return "COLORS: " + SPEC_COLORS[spec.color];
  }

  function specTurnKnob(k) {
    if (k === 0) spec.mode = (spec.mode + 1) % 3;
    if (k === 1) spec.amp = (spec.amp + 1) % 3;
    if (k === 2) spec.color = (spec.color + 1) % 3;
    let t = spec.turn[k] + 40;
    if (t > 60) t = -60;
    spec.turn[k] = t;
    specSavePrefs();
    specApplyKnobs();
    specDrawn = [];
    specPaint();
  }

  function specApplyKnobs() {
    const kx = [128, 162, 196];
    specKnobs.forEach((kn) => {
      kn.tick.setAttribute("transform", "rotate(" + spec.turn[kn.k] + " " + kx[kn.k] + " 167)");
      kn.title.textContent = specKnobTitle(kn.k);
    });
  }

  function buildSpectrum(defs) {
    specGrad(defs, "vwSpecBody", 0, 1, [[0, "#24272D"], [0.12, "#1D1F24"], [1, "#17191C"]]);
    specGrad(defs, "vwSpecChrome", 1, 0, [[0, "#6E747C"], [0.35, "#DDE1E6"], [0.6, "#A7ADB5"], [1, "#5B6169"]]);
    specGrad(defs, "vwSpecBezel", 0, 1, [[0, "#3A3E45"], [1, "#22252A"]]);
    specGrad(defs, "vwSpecGlass", 1, 1, [[0, "#111317"], [0.5, "#090A0C"], [1, "#07080A"]]);
    const clip = s("clipPath", { id: "vwSpecGlassClip" }, defs);
    s("rect", { x: 24, y: 25, width: 276, height: 108, rx: 3 }, clip);

    const unit = s("g", { "class": "vw-spectrum", transform: "translate(" + SPEC_X + " " + SPEC_Y + ")" }, svg);
    const Wd = SPEC_W;
    const Hd = SPEC_H;
    const body = "M0 23 L12 11 L112 11 L118 9 L206 9 L212 11 L312 11 L324 23 L324 163 L314 178 L214 178 L206 146 L118 146 L110 178 L10 178 L0 163 Z";

    // contact shadow
    s("ellipse", { cx: Wd / 2, cy: Hd + 3, rx: Wd * 0.5, ry: 7, fill: "#000000", opacity: 0.55, filter: "url(#vwBlur)" }, unit);

    // brushed-chrome rods peeking behind the top
    [96, 222].forEach((rx) => {
      s("rect", { x: rx, y: 0, width: 6, height: 14, rx: 2, fill: "url(#vwSpecChrome)" }, unit);
      s("rect", { x: rx + 1, y: 0.6, width: 1.2, height: 12, fill: "#FFFFFF", opacity: 0.45 }, unit);
    });

    // chassis
    s("path", { d: body, fill: "url(#vwSpecBody)", stroke: "#2E3238", "stroke-width": 1 }, unit);
    s("path", { d: "M1 23 L13 12 L112 12 L118 10 L206 10 L212 12 L311 12 L323 23", fill: "none", stroke: "#3A3F47", "stroke-width": 1, opacity: 0.9 }, unit);
    s("path", { d: body, fill: "#FFFFFF", opacity: 0.015 }, unit);
    // raised centre lip
    s("path", { d: "M118 9 L206 9 L206 13 L118 13 Z", fill: "#2A2D33" }, unit);
    s("line", { x1: 119, y1: 9.4, x2: 205, y2: 9.4, stroke: "#4A4F57", "stroke-width": 0.8 }, unit);

    // display bezel + glass
    s("rect", { x: 17, y: 19, width: 290, height: 120, rx: 6, fill: "url(#vwSpecBezel)" }, unit);
    s("rect", { x: 20, y: 22, width: 284, height: 114, rx: 4.5, fill: "#0B0C0E" }, unit);
    s("rect", { x: 24, y: 25, width: 276, height: 108, rx: 3, fill: "url(#vwSpecGlass)" }, unit);
    s("rect", { x: 24.5, y: 25.5, width: 275, height: 107, rx: 3, fill: "none", stroke: "#000000", "stroke-width": 1, opacity: 0.8 }, unit);

    // 25 columns x 13 segments
    const gx0 = 31, gy0 = 32, gw = 262, gh = 96;
    const colW = 8.6;
    const colGap = (gw - SPEC_COLS * colW) / (SPEC_COLS - 1);
    const segGap = 1.7;
    const segH = (gh - (SPEC_SEGS - 1) * segGap) / SPEC_SEGS;
    const segLayer = s("g", { "clip-path": "url(#vwSpecGlassClip)" }, unit);
    specSegs = [];
    for (let c = 0; c < SPEC_COLS; c++) {
      const col = [];
      const x = gx0 + c * (colW + colGap);
      for (let k = 0; k < SPEC_SEGS; k++) {
        const y = gy0 + gh - (k + 1) * segH - k * segGap;
        col.push(s("rect", { x: x.toFixed(3), y: y.toFixed(3), width: colW, height: segH.toFixed(3), rx: 1.8, fill: "#FFFFFF", opacity: 0.035 }, segLayer));
      }
      specSegs.push(col);
    }

    // diagonal glass sheen, top-right
    const sheen = s("g", { "clip-path": "url(#vwSpecGlassClip)", "pointer-events": "none" }, unit);
    s("polygon", { points: "214,25 262,25 206,133 170,133", fill: "#FFFFFF", opacity: 0.035 }, sheen);
    s("polygon", { points: "270,25 284,25 234,133 224,133", fill: "#FFFFFF", opacity: 0.025 }, sheen);

    // notched control bay
    s("path", { d: "M110 178 L118 146 L206 146 L214 178 Z", fill: "#15171A" }, unit);
    s("path", { d: "M119.5 148.5 L204.5 148.5", stroke: "#000000", "stroke-width": 1.6, opacity: 0.6 }, unit);
    s("path", { d: "M110 178 L118 146 L206 146 L214 178", fill: "none", stroke: "#2C3036", "stroke-width": 0.9 }, unit);

    const knobX = [128, 162, 196];
    const knobLabels = ["MODES | MENU", "AMPLITUDE", "COLORS"];
    specKnobs = [];
    for (let k = 0; k < 3; k++) {
      const cx = knobX[k];
      const cy = 167;
      const g = s("g", { "class": "vw-knob", "data-knob": k }, unit);
      const title = s("title", {}, g);
      s("text", { x: cx, y: 156.5, "text-anchor": "middle", "font-family": SANS, "font-size": 4.6, "font-weight": 600, "letter-spacing": 0.2, fill: "#F2F2F2" }, g).textContent = knobLabels[k];
      s("circle", { cx: cx, cy: cy + 1.2, r: 10.2, fill: "#000000", opacity: 0.55 }, g);
      s("circle", { cx: cx, cy: cy, r: 9.6, fill: "#2C2F35" }, g);
      s("circle", { cx: cx, cy: cy, r: 9, fill: "#17191C" }, g);
      s("circle", { cx: cx - 2.5, cy: cy - 2.5, r: 5, fill: "#FFFFFF", opacity: 0.05 }, g);
      const tick = s("g", {}, g);
      s("line", { x1: cx, y1: cy - 2, x2: cx, y2: cy - 7.6, stroke: "#FFFFFF", "stroke-width": 1.4, "stroke-linecap": "round" }, tick);
      s("circle", { cx: cx, cy: cy, r: 13, fill: "transparent" }, g);
      g.addEventListener("click", (ev) => { ev.stopPropagation(); specTurnKnob(k); });
      specKnobs.push({ tick: tick, title: title, k: k });
    }

    // angled bottom-corner vent grilles, 4 horizontal slots each
    [["l", "M12 154 L52 154 L52 174 L15 174 L10 169 L10 158 Z"], ["r", "M272 154 L312 154 L314 158 L314 169 L309 174 L272 174 Z"]].forEach((v) => {
      s("path", { d: v[1], fill: "#141619", stroke: "#30343B", "stroke-width": 0.8 }, unit);
      for (let i = 0; i < 4; i++) {
        s("rect", { x: v[0] === "l" ? 17 : Wd - 47, y: 158.2 + i * 3.6, width: 30, height: 1.4, rx: 0.6, fill: "#07080A" }, unit);
      }
    });

    specApplyKnobs();
    specDrawn = [];
    specPaint();
  }

  // smoothly resample live.bands (any length, 0-1 or 0-255) to 25 columns
  function specSampleBands(bands, c) {
    const n = bands.length;
    if (!n) return 0;
    const norm = (v) => { v = Number(v) || 0; if (v > 1) v = v / 255; return Math.max(0, Math.min(1, v)); };
    if (n === 1) return norm(bands[0]);
    const pos = (c / (SPEC_COLS - 1)) * (n - 1);
    const i0 = Math.floor(pos);
    const i1 = Math.min(n - 1, i0 + 1);
    const f = pos - i0;
    return norm(bands[i0]) * (1 - f) + norm(bands[i1]) * f;
  }

  function specStep(now) {
    const dt = specLastT ? Math.min(0.05, Math.max(0, (now - specLastT) / 1000)) : 1 / 60;
    specLastT = now;
    const st = lastState || {};
    const on = !!st.listening;
    const bands = (live && live.bands) || [];
    const gain = SPEC_AMP_GAIN[spec.amp];
    for (let c = 0; c < SPEC_COLS; c++) {
      const target = on ? Math.min(1, specSampleBands(bands, c) * gain) : 0;
      const lv = specLevels[c];
      const rate = target > lv ? 14 : on ? 5 : 2.6;
      let next = lv + (target - lv) * Math.min(1, dt * rate);
      if (next < 0.004) next = 0;
      specLevels[c] = next;
      specPeaks[c] = Math.max(specPeaks[c] - dt * 0.28, next);
    }
    specStandby += ((on ? 0 : 1) - specStandby) * Math.min(1, dt * 2.2);
    specDrawAcc += dt * 1000;
    if (specDrawAcc >= SPEC_FRAME_MS) {
      specDrawAcc = specDrawAcc % SPEC_FRAME_MS;
      specPaint();
    }
  }

  function specPaint() {
    if (!specSegs.length) return;
    const pal = SPEC_PALETTES[spec.color];
    const mid = (SPEC_SEGS - 1) / 2;
    for (let c = 0; c < SPEC_COLS; c++) {
      const lvl = Math.max(0, Math.min(1, specLevels[c]));
      const lit = Math.round(lvl * SPEC_SEGS);
      const peakSeg = Math.round(Math.max(0, Math.min(1, specPeaks[c])) * SPEC_SEGS) - 1;
      for (let k = 0; k < SPEC_SEGS; k++) {
        let on = false;
        let isPeak = false;
        if (spec.mode === 2) {
          const d = Math.abs(k - mid);
          on = d < lit / 2 + 0.01 && lit > 0;
        } else {
          on = k < lit;
          if (spec.mode === 1 && peakSeg >= 0 && k === peakSeg && peakSeg >= lit) isPeak = true;
        }
        const base = specSegColor(pal, spec.mode === 2 ? Math.round((Math.abs(k - mid) / mid) * (SPEC_SEGS - 1)) : k);
        let fill, opacity, glow;
        if (on || isPeak) {
          fill = base; opacity = isPeak ? "0.92" : "1"; glow = "drop-shadow(0 0 2.2px " + base + ")";
        } else {
          const standbyRow = k === 0 && specStandby > 0.01;
          fill = standbyRow ? pal[0] : "#FFFFFF";
          opacity = standbyRow ? (0.1 + 0.22 * specStandby).toFixed(3) : "0.035";
          glow = "";
        }
        const key = fill + "|" + opacity + "|" + glow;
        const idx = c * SPEC_SEGS + k;
        if (specDrawn[idx] === key) continue;
        specDrawn[idx] = key;
        const r = specSegs[c][k];
        r.setAttribute("fill", fill);
        r.setAttribute("opacity", opacity);
        r.style.filter = glow;
      }
    }
  }

  function buildScene() {
    const f = finish;
    clear(svg);
    const defs = s("defs", {}, svg);
    buildDefs(defs);

    // wall (continuous across the left 25% icon-safe zone)
    s("rect", { width: W, height: H, fill: "url(#vwWall)" }, svg);
    if (f.slats) {
      const sl = s("g", {}, svg);
      for (let x = 0; x < W; x += 28) {
        s("rect", { x: x, y: 0, width: 18, height: H, fill: "#1B2028" }, sl);
        s("rect", { x: x + 18, y: 0, width: 10, height: H, fill: "#0B0D11" }, sl);
      }
    }
    s("rect", { width: W, height: H, filter: "url(#vwNoise)", opacity: f.wallNoise, style: "mix-blend-mode:overlay" }, svg);

    // shelves + lights
    const shelves = s("g", {}, svg);
    for (let r = 0; r < ROWS; r++) {
      const top = ROW_TOP0 + r * PITCH_Y + WS;
      const x1 = WALL_X0 - 22;
      const x2 = WALL_X0 + (COLS - 1) * PITCH_X + WS + 22;
      if (r === 0) {
        s("polygon", {
          points: (WALL_CX - 90) + ",0 " + (WALL_CX + 90) + ",0 " + (x2 - 10) + "," + (top + 10) + " " + (x1 + 10) + "," + (top + 10),
          fill: "url(#vwCone)", opacity: f.lightOpacity * 0.8,
        }, shelves);
      }
      s("rect", { x: x1 + 4, y: top + LEDGE_H, width: x2 - x1 - 4, height: 10, fill: "#000000", opacity: f.shadow * 0.5, filter: "url(#vwBlur)" }, shelves);
      s("rect", { x: x1, y: top, width: x2 - x1, height: 4, fill: f.ledgeTop }, shelves);
      s("rect", { x: x1, y: top + 4, width: x2 - x1, height: LEDGE_H - 4, fill: f.ledgeFace }, shelves);
      s("rect", { x: x1, y: top + LEDGE_H - 1.5, width: x2 - x1, height: 1.5, fill: f.ledgeEdge }, shelves);
      s("line", { x1: x1 + 6, y1: top + 2, x2: x2 - 6, y2: top + 2, stroke: f.ledgeGrain, "stroke-width": 0.8, opacity: 0.45 }, shelves);
      s("path", { d: "M" + (x1 + 30) + " " + (top + LEDGE_H) + " v12 h-4 v-12 Z", fill: f.ledgeEdge }, shelves);
      s("path", { d: "M" + (x2 - 30) + " " + (top + LEDGE_H) + " v12 h4 v-12 Z", fill: f.ledgeEdge }, shelves);
    }

    els.wall = s("g", {}, svg);

    // wall index label
    const idx = s("g", {}, svg);
    s("line", { x1: WALL_X0 - 22, y1: 846, x2: WALL_X0 + 40, y2: 846, stroke: f.line, "stroke-width": 1 }, idx);
    els.index = s("text", { x: WALL_X0 + 52, y: 850, "font-family": SANS, "font-size": 12, "letter-spacing": 3, fill: f.muted }, idx);

    // ---------- Now Playing hero stand ----------
    const hero = s("g", {}, svg);
    s("polygon", {
      points: (HERO_X + 120) + ",0 " + (HERO_X + 260) + ",0 " + (HERO_X + 420) + "," + (HERO_LEDGE_Y + 10) + " " + (HERO_X - 60) + "," + (HERO_LEDGE_Y + 10),
      fill: "url(#vwCone)", opacity: f.lightOpacity * (cfg.finish === "slate" ? 1.6 : 1.15),
    }, hero);
    if (cfg.finish === "slate") s("ellipse", { cx: HERO_X + 180, cy: HERO_CY, rx: 240, ry: 200, fill: "url(#vwSpot)", opacity: 0.14 }, hero);

    // LP half pulled out, drawn behind the sleeve. Static: it never rotates.
    const lp = s("g", { transform: "translate(" + HERO_CX + " " + HERO_CY + ")" }, hero);
    s("circle", { cx: 8, cy: 10, r: HERO_R, fill: "#000000", opacity: f.shadow * 0.8, filter: "url(#vwBlur)" }, lp);
    s("circle", { cx: 0, cy: 0, r: HERO_R + 7, fill: "url(#vwDiscHalo)" }, lp);
    s("circle", { cx: 0, cy: 0, r: HERO_R, fill: "#141416" }, lp);
    for (let r = 36; r <= HERO_R - 3; r += 2.6) {
      s("circle", { cx: 0, cy: 0, r: r, fill: "none", stroke: "#FFFFFF", "stroke-width": 0.5, opacity: 0.05 + rnd(r) * 0.06 }, lp);
    }
    els.lpBlank = s("circle", { cx: 0, cy: 0, r: 33, fill: "#2A2622" }, lp);
    els.lpLabel = s("image", { x: -33, y: -33, width: 66, height: 66, preserveAspectRatio: "xMidYMid slice", "clip-path": "url(#vwLabelClip)" }, lp);
    s("circle", { cx: 0, cy: 0, r: 33, fill: "none", stroke: "#000000", "stroke-width": 1, opacity: 0.4 }, lp);
    s("circle", { cx: 0, cy: 0, r: 3.2, fill: "#D9D3C7" }, lp);
    s("circle", { cx: 0, cy: 0, r: HERO_R, fill: "url(#vwVinylSheen)" }, lp);
    s("circle", { cx: 0, cy: 0, r: HERO_R - 0.5, fill: "none", stroke: "#FFFFFF", "stroke-width": 1, opacity: 0.28 }, lp);

    // sleeve
    s("rect", { x: HERO_X + 8, y: HERO_Y + 12, width: HERO_S, height: HERO_S, fill: "#000000", opacity: f.shadow * 0.8, filter: "url(#vwBlur)" }, hero);
    els.heroSleeve = s("g", {}, hero);
    s("rect", { x: HERO_X + 0.5, y: HERO_Y + 0.5, width: HERO_S - 1, height: HERO_S - 1, fill: "none", stroke: "#FFFFFF", "stroke-width": 1.2, opacity: 0.25 }, hero);
    s("rect", { x: HERO_X, y: HERO_Y, width: HERO_S, height: HERO_S, fill: "url(#vwSleeveSheen)", opacity: 0.55 }, hero);
    s("rect", { x: HERO_X, y: HERO_Y, width: 4, height: HERO_S, fill: "#000000", opacity: 0.2 }, hero);
    s("rect", { x: HERO_X + HERO_S - 3, y: HERO_Y, width: 3, height: HERO_S, fill: "#000000", opacity: 0.35 }, hero);

    // hero ledge, a touch deeper, with a front lip
    const lw = HERO_S + HERO_R + 60;
    s("rect", { x: HERO_X - 26, y: HERO_LEDGE_Y + 16, width: lw, height: 18, fill: "#000000", opacity: f.shadow * 0.5, filter: "url(#vwBlur)" }, hero);
    s("rect", { x: HERO_X - 26, y: HERO_LEDGE_Y, width: lw, height: 6, fill: f.ledgeTop }, hero);
    s("rect", { x: HERO_X - 26, y: HERO_LEDGE_Y + 6, width: lw, height: 10, fill: f.ledgeFace }, hero);
    s("rect", { x: HERO_X - 26, y: HERO_LEDGE_Y + 14.5, width: lw, height: 1.5, fill: f.ledgeEdge }, hero);
    s("rect", { x: HERO_X - 26, y: HERO_LEDGE_Y - 7, width: lw, height: 7, rx: 1.5, fill: f.ledgeTop, opacity: 0.9 }, hero);
    s("rect", { x: HERO_X - 26, y: HERO_LEDGE_Y - 7, width: lw, height: 1.2, fill: "#FFFFFF", opacity: 0.25 }, hero);

    // plaque
    const pl = s("g", { transform: "translate(" + (HERO_X - 2) + " " + (HERO_LEDGE_Y + 44) + ")" }, hero);
    s("rect", { x: 0, y: 0, width: 132, height: 26, rx: 2, fill: f.plaque }, pl);
    s("rect", { x: 1.5, y: 1.5, width: 129, height: 23, rx: 1.5, fill: "none", stroke: f.plaqueEdge, "stroke-width": 0.8, opacity: 0.7 }, pl);
    [[7, 7], [125, 7], [7, 19], [125, 19]].forEach((p) => s("circle", { cx: p[0], cy: p[1], r: 1.4, fill: f.plaqueText, opacity: 0.6 }, pl));
    s("text", { x: 66, y: 17.5, "text-anchor": "middle", "font-family": SANS, "font-size": 11, "font-weight": 700, "letter-spacing": 3, fill: f.plaqueText }, pl).textContent = "NOW PLAYING";

    // text
    els.title = s("text", { x: HERO_X - 2, y: HERO_LEDGE_Y + 114, "font-family": SERIF, "font-size": 28, fill: f.text }, hero);
    els.artist = s("text", { x: HERO_X - 2, y: HERO_LEDGE_Y + 142, "font-family": SANS, "font-size": 16, fill: f.muted }, hero);
    els.emptyTitle = s("text", { x: HERO_X - 2, y: HERO_LEDGE_Y + 112, "font-family": SERIF, "font-style": "italic", "font-size": 26, fill: f.text }, hero);
    els.emptyTitle.textContent = "Listening for your first record\u2026";
    els.emptyStatus = s("text", { x: HERO_X - 2, y: HERO_LEDGE_Y + 140, "font-family": SANS, "font-size": 12, "letter-spacing": 2.5, fill: f.muted }, hero);
    els.dot = s("circle", { cx: HERO_X + 3, cy: HERO_LEDGE_Y + 168, r: 4, fill: "#E0574A" }, hero);
    els.status = s("text", { x: HERO_X + 14, y: HERO_LEDGE_Y + 172, "font-family": SANS, "font-size": 11, "letter-spacing": 2, fill: f.muted }, hero);

    // progress + time
    els.elapsed = s("text", { x: HERO_X - 2, y: HERO_LEDGE_Y + 206, "font-family": SANS, "font-size": 12, fill: f.muted }, hero);
    s("line", { x1: HERO_X + 40, y1: HERO_LEDGE_Y + 202, x2: HERO_X + 300, y2: HERO_LEDGE_Y + 202, stroke: f.line, "stroke-width": 1.2 }, hero);
    els.progress = s("line", { x1: HERO_X + 40, y1: HERO_LEDGE_Y + 202, x2: HERO_X + 40, y2: HERO_LEDGE_Y + 202, stroke: f.accent, "stroke-width": 1.6 }, hero);
    els.duration = s("text", { x: HERO_X + 310, y: HERO_LEDGE_Y + 206, "font-family": SANS, "font-size": 12, fill: f.muted }, hero);

    // retro desktop spectrum unit (below the progress bar)
    buildSpectrum(defs);

    s("rect", { width: W, height: H, fill: "url(#vwVignette)", "pointer-events": "none" }, svg);
    wallSig = "";
    heroSig = "";
  }

  function blankSleeve(parent, x, y, size) {
    const g = s("g", { transform: "translate(" + x + " " + y + ") scale(" + size / 200 + ")" }, parent);
    s("rect", { width: 200, height: 200, fill: "#3A332C" }, g);
    s("rect", { x: 14, y: 14, width: 172, height: 172, fill: "none", stroke: "#6B5F50", "stroke-width": 1.5, "stroke-dasharray": "4 4" }, g);
    s("circle", { cx: 100, cy: 92, r: 34, fill: "none", stroke: "#7A6C5A", "stroke-width": 1.5 }, g);
    s("circle", { cx: 100, cy: 92, r: 8, fill: "#7A6C5A" }, g);
    const t = s("text", { x: 100, y: 160, "text-anchor": "middle", "font-family": SANS, "font-size": 11, "letter-spacing": 3, fill: "#9A8B78" }, g);
    t.textContent = "ARCHIVAL";
  }

  // ---------- dynamic rendering ----------
  function currentStandKey(collection) {
    const st = lastState || {};
    const t = trackOf(st);
    if (pickedKey && pickedForTrack === trackKey(t)) return pickedKey;
    if (!t) return null;
    const url = trackArt(t);
    if (!url) return null;
    const hit = seen.find((x) => x.url === url);
    if (hit && hit.fp) {
      let best = null, bd = Infinity;
      for (const c of collection) { const d = fpDistance(hit.fp, c.fp); if (d < bd) { bd = d; best = c; } }
      if (best && bd <= 3) return best.key;
    }
    const byUrl = collection.find((c) => c.url === url);
    if (byUrl) return byUrl.key;
    return seen.length ? null : null;
  }

  function update() {
    if (!mounted || !svg) return;
    const st = lastState || {};
    const t = trackOf(st);
    const collection = buildCollection();
    const count = collection.length;
    let standKey = currentStandKey(collection);
    if (pickedKey && pickedForTrack === trackKey(t) && collection.some((c) => c.key === pickedKey)) standKey = pickedKey;

    // a clicked sleeve shows its own cover on the stand; live tracks keep their own stable artwork URL
    let stand = null;
    if (standKey) stand = collection.find((c) => c.key === standKey) || null;
    const picked = !!(stand && pickedKey && stand.key === pickedKey && pickedForTrack === trackKey(t));
    const liveArt = trackArt(t);
    const standUrl = picked ? stand.url : (liveArt || (stand ? stand.url : ""));
    const showTrack = !!t || picked;

    // keep the currently playing / stand record off the back wall rack
    const standFp = stand && stand.fp ? stand.fp : null;
    const wallPool = collection.filter((c) => {
      if (standKey && c.key === standKey) return false;
      if (showTrack && standUrl && c.url === standUrl) return false;
      if (showTrack && standFp && c.fp && fpDistance(standFp, c.fp) <= 3) return false;
      return true;
    });
    const wall = wallPool.slice(0, CAPACITY);
    const overflow = Math.max(0, wallPool.length - CAPACITY);

    const sig = wall.map((c) => c.key + "=" + c.url).join(",") + "|" + standKey + "|" + cfg.finish;
    if (sig !== wallSig) {
      wallSig = sig;
      clear(els.wall);
      wall.forEach((item, k) => {
        const r = Math.floor(k / COLS);
        const c = k % COLS;
        const x = WALL_X0 + c * PITCH_X;
        const y = ROW_TOP0 + r * PITCH_Y;
        const g = s("g", { "class": "vw-sleeve" }, els.wall);
        const lift = s("g", { "class": "vw-lift" }, g);
        s("rect", { x: x + 5, y: y + 8, width: WS, height: WS, fill: "#000000", opacity: finish.shadow * 0.55, filter: "url(#vwBlur)" }, lift);
        const img = s("image", { x: x, y: y, width: WS, height: WS, preserveAspectRatio: "xMidYMid slice" }, lift);
        img.setAttribute("href", item.url);
        img.addEventListener("error", () => { g.style.display = "none"; });
        s("rect", { x: x + 0.5, y: y + 0.5, width: WS - 1, height: WS - 1, fill: "none", stroke: "#FFFFFF", "stroke-width": 1, opacity: 0.22 }, lift);
        s("rect", { x: x, y: y, width: WS, height: WS, fill: "url(#vwSleeveSheen)", opacity: 0.5 }, lift);
        s("rect", { x: x, y: y, width: 3, height: WS, fill: "#000000", opacity: 0.18 }, lift);
        s("rect", { x: x - 4, y: y - 4, width: WS + 8, height: WS + 8, fill: "transparent" }, g);
        g.addEventListener("click", () => {
          pickedKey = item.key;
          pickedForTrack = trackKey(trackOf(lastState || {}));
          heroSig = "";
          update();
        });
      });
    }

    let label;
    if (count === 0) label = "0 RECORDS IN COLLECTION";
    else if (count === 1) label = "1 RECORD COLLECTED";
    else label = count + " RECORDS IN CACHE";
    if (overflow > 0) label += "  \u00b7  SHOWING " + CAPACITY + (cfg.order === "shuffle" ? " SHUFFLED" : (cacheItems.some((c) => c.mtime > 0) ? " MOST RECENT" : ""));
    els.index.textContent = label;

    renderHero(st, t, standUrl, showTrack, stand, standKey);
  }

  function renderHero(st, t, standUrl, showTrack, stand, standKey) {
    const listening = !!st.listening;
    const picked = !!(stand && pickedKey && stand.key === pickedKey && pickedForTrack === trackKey(t));
    const empty = !showTrack || !standUrl;
    const artSig = empty ? ("EMPTY|" + cfg.finish) : ((picked ? ("P:" + standKey) : ("L:" + standUrl)) + "|" + cfg.finish);
    if (artSig !== heroArtSig) {
      const artChanged = heroArtSig !== "" && heroArtSig.split("|")[0] !== artSig.split("|")[0];
      heroArtSig = artSig;
      clear(els.heroSleeve);
      if (empty) {
        blankSleeve(els.heroSleeve, HERO_X, HERO_Y, HERO_S);
        els.lpBlank.style.display = "";
        els.lpLabel.style.display = "none";
      } else {
        const img = s("image", { x: HERO_X, y: HERO_Y, width: HERO_S, height: HERO_S, preserveAspectRatio: "xMidYMid slice" }, els.heroSleeve);
        if (artChanged) img.setAttribute("class", "vw-hero-swap");
        img.setAttribute("href", standUrl);
        img.addEventListener("error", () => {
          if (img.parentNode) img.parentNode.removeChild(img);
          blankSleeve(els.heroSleeve, HERO_X, HERO_Y, HERO_S);
        });
        els.lpBlank.style.display = "none";
        els.lpLabel.style.display = "";
        els.lpLabel.setAttribute("href", standUrl);
      }
    }

    const sig = [empty, standUrl, t ? trackKey(t) : "", listening, !!st.auto, !!st.identifying, picked, cfg.finish].join("|");
    if (sig !== heroSig) {
      heroSig = sig;

      const showText = !empty;
      [els.title, els.artist, els.dot, els.status].forEach((e) => { e.style.display = showText ? "" : "none"; });
      [els.emptyTitle, els.emptyStatus].forEach((e) => { e.style.display = showText ? "none" : ""; });

      if (showText) {
        let title = t && !picked ? String(t.title || t.album || "Unknown title") : "";
        let artist = t && !picked ? String(t.artist || "") : "";
        if (picked) { title = "From your collection"; artist = ""; }
        if (t && !picked && t.manual && t.year) artist += (artist ? " \u00b7 " : "") + String(t.year);
        fitText(els.title, title, TEXT_MAX_W, 28, 18);
        fitText(els.artist, artist, TEXT_MAX_W, 16, 12);
        els.dot.setAttribute("fill", listening ? "#E0574A" : finish.line);
        if (!listening) els.status.textContent = "LISTENING OFF \u00b7 PAUSED";
        else if (st.identifying) els.status.textContent = "LISTENING \u00b7 IDENTIFYING\u2026";
        else els.status.textContent = "LISTENING \u00b7 AUTO-ID " + (st.auto ? "ON" : "OFF") + " \u00b7 MATCHED";
      } else {
        // shortened so the empty-state line stays inside TEXT_MAX_W and clear of the wall sleeves
        els.emptyStatus.textContent = listening
          ? "\u25cf LISTENING \u00b7 WAITING FOR A MATCH"
          : "\u25cb LISTENING OFF";
      }
    }

    // progress
    const dur = t && !picked ? Number(t.duration_s) : NaN;
    if (empty || !t || picked) {
      els.elapsed.textContent = empty ? "0:00" : "";
      els.duration.textContent = empty ? "\u2013:\u2013\u2013" : "";
      els.progress.setAttribute("x2", String(HERO_X + 40));
    } else if (isFinite(dur) && dur > 0) {
      let el = trackOffset + (performance.now() - trackSince) / 1000;
      if (!listening) el = trackOffset;
      el = Math.min(dur, Math.max(0, el));
      els.elapsed.textContent = fmtTime(el);
      els.duration.textContent = fmtTime(dur);
      els.progress.setAttribute("x2", String(HERO_X + 40 + 260 * (el / dur)));
    } else {
      const el = listening ? trackOffset + (performance.now() - trackSince) / 1000 : trackOffset;
      els.elapsed.textContent = fmtTime(el);
      els.duration.textContent = "\u2013:\u2013\u2013";
      els.progress.setAttribute("x2", String(HERO_X + 40));
    }
  }

  function tick() {
    if (!mounted) return;
    const st = lastState || {};
    const active = !!st.listening;
    specStep(performance.now());
    // keep the progress bar moving between state polls
    if (els.progress && heroSig) {
      const t = trackOf(st);
      const dur = t ? Number(t.duration_s) : NaN;
      if (t && isFinite(dur) && dur > 0 && st.listening && !(pickedKey && pickedForTrack === trackKey(t))) {
        const el = Math.min(dur, Math.max(0, trackOffset + (performance.now() - trackSince) / 1000));
        els.elapsed.textContent = fmtTime(el);
        els.progress.setAttribute("x2", String(HERO_X + 40 + 260 * (el / dur)));
      }
    }
    raf = requestAnimationFrame(tick);
  }

  async function loadInitial() {
    const a = api();
    let c = null;
    try {
      if (a && a.get_theme_config) {
        const r = await a.get_theme_config("vinylwall");
        c = r && r.config;
      }
    } catch (e) { c = null; }
    if (!mounted) return;
    if (window.DISCPLAY_THEME_CONFIG && !c) c = window.DISCPLAY_THEME_CONFIG;
    const next = normalizeConfig(c);
    const finishChanged = next.finish !== cfg.finish;
    cfg = next;
    finish = FINISHES[cfg.finish];
    if (root) root.setAttribute("data-finish", cfg.finish);
    if (finishChanged) { buildScene(); heroArtSig = ""; heroSig = ""; wallSig = ""; }
    update();
    await scanCache();
  }

  window.DISCPLAY_PACK = {
    mount(stageEl, liveRef) {
      stage = stageEl;
      live = liveRef;
      mounted = true;
      specLoadPrefs();
      loadRecentNames();
      specLastT = 0;
      cfg = normalizeConfig(window.DISCPLAY_THEME_CONFIG || null);
      finish = FINISHES[cfg.finish];
      root = document.createElement("div");
      root.className = "vw-root";
      root.setAttribute("data-finish", cfg.finish);
      svg = s("svg", { "class": "vw-stage", viewBox: "0 0 1600 900", preserveAspectRatio: "xMidYMid meet" });
      root.appendChild(svg);
      stage.appendChild(root);
      buildScene();
      lastState = (live && live.state) || null;
      const t0 = trackOf(lastState);
      if (t0) {
        lastTrackKey = trackKey(t0);
        trackSince = performance.now();
        trackOffset = Number(t0.offset_s) || 0;
        rememberArt(t0);
      }
      update();
      raf = requestAnimationFrame(tick);
      loadInitial();
    },

    render(state) {
      if (!mounted) return;
      lastState = state;
      const t = trackOf(state);
      const key = trackKey(t);
      if (t && key !== lastTrackKey) {
        lastTrackKey = key;
        trackSince = performance.now();
        trackOffset = Number(t.offset_s) || 0;
        pickedKey = null;
        rememberArt(t);
        scanCache(); // a newly identified cover may have just been saved to cache/
      } else if (!t && lastTrackKey && !state.listening) {
        // keep the last record on the stand while idle; nothing to reset
      }
      update();
    },

    onConfig(next) {
      if (!mounted) return;
      const prev = cfg;
      cfg = normalizeConfig(next);
      finish = FINISHES[cfg.finish];
      if (root) root.setAttribute("data-finish", cfg.finish);
      if (prev.finish !== cfg.finish) buildScene();
      if (prev.order !== cfg.order && cfg.order === "shuffle") shuffleSeed = Math.floor(Math.random() * 1e9);
      wallSig = "";
      heroSig = "";
      heroArtSig = "";
      update();
      if (prev.cache_folder !== cfg.cache_folder) { cacheItems = []; scanCache(); }
    },

    unmount() {
      mounted = false;
      scanSeq++;
      if (rescanTimer) clearInterval(rescanTimer);
      if (raf) cancelAnimationFrame(raf);
      rescanTimer = null;
      raf = 0;
      if (root && root.parentNode) root.parentNode.removeChild(root);
      root = null; svg = null; stage = null;
      cacheItems = []; seen = []; lastState = null; lastTrackKey = null; pickedKey = null;
      wallSig = ""; heroSig = ""; heroArtSig = "";
      for (const k in els) delete els[k];
    },
  };

})();
