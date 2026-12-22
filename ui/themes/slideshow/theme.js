/* Photo Slideshow pack - Chanelle Moon's "DiscPlay · Photo Slideshow Theme" design.
   mount(root, live)  builds the stage and loads the theme settings + photo list from Python
   render(state)      song / album art / listening state for the bottom-right music overlay
   onConfig(cfg)      called by the host when Theme Settings are saved (no restart)
   unmount()          stops timers and animation
   Local photos come from Python's read-only localhost image server (list_theme_images). */
(function () {
  "use strict";

  const DEFAULTS = {
    photo_dir: "", include_subfolders: true, orientation: "both", transition: "pullback",
    interval_sec: 10, shuffle: true, overlay: "whisper",
  };
  const MOTIONS = ["pullback", "kenburns", "drift"];
  const RANDOM_POOL = ["pullback", "kenburns", "drift", "fade", "cut"];
  const PEEK_MS = 8000;
  const VIZ_BARS = 10;
  const FALLBACK_COVER = "themes/broadway/broadway_fallback_cover.jpg";

  let root = null;
  let live = null;
  let els = {};
  let cfg = Object.assign({}, DEFAULTS);
  let items = [];
  let order = [];
  let pos = -1;
  let front = 0; // index of the layer currently on top (0 = A, 1 = B)
  let layers = [];
  let current = null;
  let slideTimer = null;
  let dropTimer = null;
  let peekTimer = null;
  let raf = 0;
  let loadSeq = 0;
  let listSeq = 0;
  let mounted = false;
  let lastTrackKey = null;
  let lastState = null;
  let coverSrc = "";
  const vizLevel = new Array(VIZ_BARS).fill(0);

  const api = () => (window.pywebview && window.pywebview.api) || null;

  function h(tag, cls) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    return e;
  }

  function normalizeConfig(c) {
    const out = Object.assign({}, DEFAULTS, c || {});
    out.photo_dir = String(out.photo_dir || "").trim();
    out.include_subfolders = !!out.include_subfolders;
    out.shuffle = !!out.shuffle;
    if (!["both", "landscape", "portrait"].includes(out.orientation)) out.orientation = "both";
    if (!["pullback", "kenburns", "fade", "cut", "drift", "random"].includes(out.transition)) out.transition = "pullback";
    if (!["whisper", "caption", "autopeek"].includes(out.overlay)) out.overlay = "whisper";
    let n = Number(out.interval_sec);
    if (!isFinite(n)) n = 10;
    out.interval_sec = Math.max(3, Math.min(300, n));
    return out;
  }

  // ---------------- layers ----------------
  function makeLayer() {
    const layer = h("div", "ss-layer");
    const bg = h("div", "ss-bg");
    const vg = h("div", "ss-vignette");
    const motion = h("div", "ss-motion");
    const img = h("img", "ss-photo");
    img.alt = "";
    img.draggable = false;
    motion.appendChild(img);
    layer.appendChild(bg);
    layer.appendChild(vg);
    layer.appendChild(motion);
    layer._img = img;
    layer._bg = bg;
    layer._motion = motion;
    return layer;
  }

  function preload(item) {
    return new Promise((resolve) => {
      if (!item) { resolve(false); return; }
      const im = new Image();
      im.onload = () => resolve(im.naturalWidth > 0);
      im.onerror = () => resolve(false);
      im.src = item.url;
    });
  }

  function pickMotion() {
    if (cfg.transition === "random") return RANDOM_POOL[Math.floor(Math.random() * RANDOM_POOL.length)];
    return cfg.transition;
  }

  function cssUrl(u) {
    return 'url("' + String(u).replace(/"/g, "%22") + '")';
  }

  async function showItem(item, cut) {
    const seq = ++loadSeq;
    const ok = await preload(item);
    if (!mounted || seq !== loadSeq) return ok;
    if (!ok) return false;

    const prevLayer = layers[front];
    const hadPrev = !!current;
    const nextIdx = hadPrev ? 1 - front : front;
    const layer = layers[nextIdx];
    const motion = hadPrev ? (cut ? "cut" : pickMotion()) : (MOTIONS.includes(cfg.transition) ? cfg.transition : "pullback");

    const portrait = item.height > item.width;
    layer.classList.toggle("is-portrait", portrait);
    layer._img.src = item.url;
    layer._bg.style.backgroundImage = portrait ? cssUrl(item.url) : "";

    const m = layer._motion;
    m.classList.remove("m-pullback", "m-kenburns", "m-drift");
    m.style.animation = "none";
    void m.offsetWidth;
    m.style.animation = "";
    root.style.setProperty("--ss-dur", (cfg.interval_sec + 1.5) + "s");
    if (motion === "pullback" || motion === "kenburns" || motion === "drift") m.classList.add("m-" + motion);

    layer.classList.remove("ss-fade-in");
    layer.style.zIndex = "2";
    if (hadPrev) prevLayer.style.zIndex = "1";
    if (hadPrev && motion !== "cut") {
      root.style.setProperty("--ss-fade", motion === "fade" ? "1.6s" : "1.2s");
      void layer.offsetWidth;
      layer.classList.add("ss-fade-in");
    }
    layer.classList.add("is-visible");
    front = nextIdx;
    current = item;

    if (dropTimer) { clearTimeout(dropTimer); dropTimer = null; }
    if (hadPrev && prevLayer !== layer) {
      const wait = motion === "cut" ? 60 : (motion === "fade" ? 1700 : 1300);
      dropTimer = setTimeout(() => {
        prevLayer.classList.remove("is-visible", "ss-fade-in");
        prevLayer._img.removeAttribute("src");
        prevLayer._bg.style.backgroundImage = "";
      }, wait);
    }
    preloadNext();
    return true;
  }

  function preloadNext() {
    if (order.length < 2) return;
    const nxt = items[order[(pos + 1) % order.length]];
    if (nxt) { const im = new Image(); im.src = nxt.url; }
  }

  function clearLayers() {
    for (const l of layers) {
      l.classList.remove("is-visible", "ss-fade-in");
      l._img.removeAttribute("src");
      l._bg.style.backgroundImage = "";
    }
    current = null;
  }

  // ---------------- playlist ----------------
  function reshuffle(keepFirst) {
    order = items.map((_, i) => i);
    if (cfg.shuffle) {
      for (let i = order.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [order[i], order[j]] = [order[j], order[i]];
      }
      if (keepFirst !== undefined && keepFirst >= 0) {
        const k = order.indexOf(keepFirst);
        if (k > 0) { [order[0], order[k]] = [order[k], order[0]]; }
      }
    }
  }

  function schedule() {
    if (slideTimer) { clearTimeout(slideTimer); slideTimer = null; }
    if (!mounted || order.length < 2) return;
    slideTimer = setTimeout(() => advance(1, false), cfg.interval_sec * 1000);
  }

  async function advance(dir, cut) {
    if (!mounted || !order.length) return;
    if (slideTimer) { clearTimeout(slideTimer); slideTimer = null; }
    const n = order.length;
    let tries = 0;
    let p = pos;
    while (tries < n) {
      p = (p + dir + n) % n;
      tries++;
      const item = items[order[p]];
      const ok = await showItem(item, cut);
      if (!mounted) return;
      if (ok) { pos = p; schedule(); return; }
      // broken / unreadable image: silently skip to the next photo
      if (n === 1) break;
    }
    schedule();
  }

  function setEmpty(isEmpty, text) {
    root.classList.toggle("is-empty", !!isEmpty);
    if (els.note) els.note.textContent = text || "";
  }

  async function reloadPhotos(keepCurrent) {
    const seq = ++listSeq;
    const a = api();
    if (!a || !a.list_theme_images) return;
    if (!cfg.photo_dir) {
      items = []; order = []; pos = -1;
      clearLayers();
      setEmpty(true, "Open Photo Slideshow Settings from the tray to choose a photo folder");
      return;
    }
    let res = null;
    try {
      res = await a.list_theme_images(cfg.photo_dir, cfg.include_subfolders, cfg.orientation);
    } catch (e) {
      res = null;
    }
    if (!mounted || seq !== listSeq) return;
    const list = (res && res.ok && Array.isArray(res.items)) ? res.items : [];
    if (!list.length) {
      items = []; order = []; pos = -1;
      clearLayers();
      setEmpty(true, res && res.ok ? "No photos to show in this folder" : "Open Photo Slideshow Settings from the tray to choose a photo folder");
      return;
    }
    const keepUrl = keepCurrent && current ? current.url : null;
    const keepName = keepCurrent && current ? current.name : null;
    items = list;
    setEmpty(false);
    let keepIdx = -1;
    if (keepName) keepIdx = items.findIndex((it) => it.name === keepName);
    reshuffle(keepIdx);
    if (keepIdx >= 0 && keepUrl) {
      pos = order.indexOf(keepIdx);
      current = items[keepIdx];
      preloadNext();
      schedule();
      return;
    }
    pos = -1;
    clearLayers();
    await advance(1, true);
  }

  // ---------------- overlay ----------------
  function buildOverlay() {
    const ov = h("div", "ss-ov ov-whisper");
    const scrim = h("div", "ss-scrim");
    const hot = h("div", "ss-hot");
    const pill = h("div", "ss-pill");
    const cover = h("div", "ss-cover");
    const cimg = h("img");
    cimg.alt = "";
    cimg.src = FALLBACK_COVER;
    const shim = h("div", "ss-shimmer");
    cover.appendChild(cimg);
    cover.appendChild(shim);
    const meta = h("div", "ss-meta");
    const l1 = h("div", "ss-line1");
    const dot = h("span", "ss-dot");
    const title = h("span", "ss-title ss-ellipsis");
    l1.appendChild(dot);
    l1.appendChild(title);
    const artist = h("span", "ss-artist ss-ellipsis");
    meta.appendChild(l1);
    meta.appendChild(artist);
    const viz = h("div", "ss-viz");
    const bars = [];
    for (let i = 0; i < VIZ_BARS; i++) {
      const b = h("i");
      viz.appendChild(b);
      bars.push(b);
    }
    pill.appendChild(cover);
    pill.appendChild(meta);
    pill.appendChild(viz);
    ov.appendChild(scrim);
    ov.appendChild(hot);
    ov.appendChild(pill);
    hot.addEventListener("mouseenter", () => { if (cfg.overlay === "autopeek") peek(false); });
    pill.addEventListener("mouseenter", () => { if (cfg.overlay === "autopeek") peek(false); });
    els.ov = ov; els.pill = pill; els.cover = cimg; els.title = title; els.artist = artist; els.bars = bars;
    return ov;
  }

  function peek(autoHide) {
    if (!els.ov) return;
    els.ov.classList.add("is-peek");
    if (peekTimer) { clearTimeout(peekTimer); peekTimer = null; }
    if (autoHide !== false || cfg.overlay === "autopeek") {
      peekTimer = setTimeout(() => {
        if (els.pill && els.pill.matches(":hover")) { peek(true); return; }
        if (els.ov) els.ov.classList.remove("is-peek");
      }, PEEK_MS);
    }
  }

  function applyOverlayMode() {
    if (!els.ov) return;
    els.ov.classList.remove("ov-whisper", "ov-caption", "ov-autopeek");
    els.ov.classList.add("ov-" + cfg.overlay);
    if (cfg.overlay === "autopeek") peek(true);
  }

  function trackKey(st) {
    const t = st && st.track;
    if (!t) return "";
    return String(t.key || "") + "|" + String(t.artist || "") + "|" + String(t.title || "") + "|" + String(t.album || "");
  }

  function renderOverlay(st) {
    if (!els.ov || !st) return;
    const listening = !!st.listening;
    const identifying = !!st.identifying;
    els.ov.classList.toggle("is-off", !listening);
    els.ov.classList.toggle("is-identifying", listening && identifying);
    const t = st.track;
    let title = "";
    let artist = "";
    if (!listening) {
      title = "Listening off";
      artist = "DiscPlay is idle";
    } else if (identifying) {
      title = "Listening \u00b7 Identifying\u2026";
      artist = "Matching audio";
    } else if (t) {
      title = String(t.title || t.album || "Unknown title");
      artist = String(t.artist || "");
      if (t.manual && t.year) artist += (artist ? " \u00b7 " : "") + String(t.year);
    } else {
      title = "Listening";
      artist = st.no_match ? "No match yet" : "";
    }
    els.title.textContent = title;
    els.artist.textContent = artist;

    const src = (t && (t.artwork || t.artwork_url)) || FALLBACK_COVER;
    if (src !== coverSrc) {
      coverSrc = src;
      els.cover.onerror = () => { els.cover.onerror = null; els.cover.src = FALLBACK_COVER; };
      els.cover.src = src;
    }

    const key = trackKey(st);
    if (lastTrackKey !== null && key && key !== lastTrackKey && cfg.overlay === "autopeek") peek(true);
    if (key || !listening) lastTrackKey = key || lastTrackKey;
    if (lastTrackKey === null) lastTrackKey = key;
  }

  function vizTick() {
    if (!mounted) return;
    const bands = (live && live.bands) || [];
    const st = lastState || {};
    const active = !!st.listening && !st.identifying;
    for (let i = 0; i < VIZ_BARS; i++) {
      let v = 0;
      if (active && bands.length) {
        // spread the bars over the lower/mid bands where music energy lives
        const idx = Math.min(bands.length - 1, Math.floor((i / VIZ_BARS) * bands.length * 0.75));
        v = Number(bands[idx]) || 0;
        if (v > 1) v = v / 255;
      }
      v = Math.max(0, Math.min(1, v));
      const prev = vizLevel[i];
      vizLevel[i] = v > prev ? prev + (v - prev) * 0.55 : prev + (v - prev) * 0.18;
      const peak = 0.55 + 0.45 * Math.abs(Math.sin(i * 1.7));
      const s = active ? Math.max(0.08, Math.min(1, vizLevel[i] * 1.6) * peak + 0.06) : 0.08;
      els.bars[i].style.transform = "scaleY(" + s.toFixed(3) + ")";
    }
    raf = requestAnimationFrame(vizTick);
  }

  // ---------------- pack contract ----------------
  async function loadInitial() {
    const a = api();
    let c = null;
    try {
      if (a && a.get_theme_config) {
        const r = await a.get_theme_config("slideshow");
        c = r && r.config;
      }
    } catch (e) { c = null; }
    if (!mounted) return;
    cfg = normalizeConfig(c);
    applyOverlayMode();
    await reloadPhotos(false);
  }

  window.DISCPLAY_PACK = {
    mount(stage, liveRef) {
      live = liveRef;
      mounted = true;
      root = h("div", "ss-root");
      layers = [makeLayer(), makeLayer()];
      front = 0;
      root.appendChild(layers[0]);
      root.appendChild(layers[1]);
      root.appendChild(h("div", "ss-bottomfade"));
      const note = h("div", "ss-note");
      els.note = note;
      root.appendChild(note);
      root.appendChild(buildOverlay());
      stage.appendChild(root);
      applyOverlayMode();
      lastTrackKey = null;
      if (live && live.state) { lastState = live.state; renderOverlay(live.state); }
      raf = requestAnimationFrame(vizTick);
      loadInitial();
    },

    render(state) {
      lastState = state;
      renderOverlay(state);
    },

    onConfig(next) {
      if (!mounted) return;
      const prev = cfg;
      cfg = normalizeConfig(next);
      const listChanged = prev.photo_dir !== cfg.photo_dir || prev.include_subfolders !== cfg.include_subfolders ||
        prev.orientation !== cfg.orientation;
      if (prev.overlay !== cfg.overlay) applyOverlayMode();
      if (listChanged) {
        reloadPhotos(prev.photo_dir === cfg.photo_dir && prev.include_subfolders === cfg.include_subfolders);
        return;
      }
      if (prev.shuffle !== cfg.shuffle) {
        const curIdx = current ? items.indexOf(current) : -1;
        reshuffle(curIdx);
        pos = curIdx >= 0 ? order.indexOf(curIdx) : -1;
      }
      if (prev.interval_sec !== cfg.interval_sec || prev.shuffle !== cfg.shuffle) schedule();
    },

    unmount() {
      mounted = false;
      loadSeq++;
      listSeq++;
      if (slideTimer) clearTimeout(slideTimer);
      if (dropTimer) clearTimeout(dropTimer);
      if (peekTimer) clearTimeout(peekTimer);
      if (raf) cancelAnimationFrame(raf);
      slideTimer = dropTimer = peekTimer = null;
      raf = 0;
      if (root && root.parentNode) root.parentNode.removeChild(root);
      root = null; els = {}; layers = []; items = []; order = []; current = null; coverSrc = "";
    },
  };
})();
