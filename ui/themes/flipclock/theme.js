/* Flip Clock pack (Midnight Olive). The host runs this file only while active.
   mount(root, live) builds the stage. render(state) shows the song.
   unmount() stops timers, observers and flips. live.bands is the host's latest spectrum.
   Album art, song title and artist are split-flap cards: when a new track is
   detected they flip in a cascade (art 0 ms, title +100 ms, artist +200 ms). */
(function () {
  "use strict";

  const FALLBACK = "themes/broadway/broadway_fallback_cover.jpg";
  // Same cached list as MiniDisc Bento, so both themes show the same history.
  const HISTORY_KEY = "discplay.bento.history";
  const HISTORY_MAX = 40;
  const THUMB_PX = 96;
  const FLIP_MS = 520;
  const BARS = 16;
  const WEEKDAYS = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"];
  const MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];

  function flapMarkup(cls, extra) {
    return '<div class="fc-flap ' + cls + '"' + (extra || "") + ">" +
      '<div class="fc-half fc-top fc-static-top"><div class="fc-inner"></div></div>' +
      '<div class="fc-half fc-bot fc-static-bot"><div class="fc-inner"></div></div>' +
      '<div class="fc-half fc-top fc-leaf fc-leaf-top" hidden><div class="fc-inner"></div></div>' +
      '<div class="fc-half fc-bot fc-leaf fc-leaf-bot" hidden><div class="fc-inner"></div></div>' +
      '<div class="fc-seam"></div><div class="fc-notch fc-notch-l"></div><div class="fc-notch fc-notch-r"></div>' +
      "</div>";
  }

  const MARKUP = [
    '<div class="fc-viewport">',
    '  <div class="fc-stage">',
    '    <div class="fc-iconzone" aria-hidden="true"></div>',
    '    <div class="fc-main">',
    '      <div class="fc-stack">',
    '        <div class="fc-cal">',
    '          <div class="fc-cal-tiles">',
    flapMarkup("fc-cal-tile fc-cal-wd"),
    flapMarkup("fc-cal-tile fc-cal-mo"),
    flapMarkup("fc-cal-tile fc-cal-dy"),
    "          </div>",
    '          <div class="fc-brand"><span>DISCPLAY</span><span class="fc-brand-dot">&middot;</span><span class="js-ampm">AM</span></div>',
    "        </div>",
    '        <div class="fc-clock">',
    flapMarkup("fc-digit fc-hh"),
    '          <div class="fc-colon"><span></span><span></span></div>',
    flapMarkup("fc-digit fc-mm"),
    "        </div>",
    '        <div class="fc-now">',
    flapMarkup("fc-art js-art"),
    '          <div class="fc-plates">',
    flapMarkup("fc-song js-song"),
    flapMarkup("fc-artist js-artist"),
    '            <div class="fc-status">',
    '              <div class="fc-status-row">',
    '                <div class="fc-state js-state"><span class="fc-dot"></span><span class="fc-state-text js-state-text">STANDBY</span><span class="fc-host-status js-status"></span></div>',
    '                <div class="fc-meter">',
    '                  <div class="fc-bars js-bars" aria-hidden="true"></div>',
    '                  <span class="fc-time"><span class="js-time">--:--</span> <span class="js-time-total"></span></span>',
    "                </div>",
    "              </div>",
    '              <div class="fc-progress"><div class="fc-progress-fill js-progress"></div></div>',
    "            </div>",
    "          </div>",
    "        </div>",
    "      </div>",
    "    </div>",
    '    <aside class="fc-history">',
    '      <div class="fc-history-head"><span class="fc-history-title">HISTORY</span><span class="fc-history-count js-history-count"></span></div>',
    '      <div class="fc-history-list js-history"></div>',
    "    </aside>",
    "  </div>",
    "</div>",
  ].join("\n");

  let root = null;
  let live = null;
  let alive = false;
  let raf = 0;
  let ro = null;
  let clockTimer = 0;
  const timers = [];
  const shownBands = new Array(32).fill(0);

  let shownKey = null; // track key, "__nomatch__", or null for standby
  let painted = false;
  let currentHistoryId = null;
  let songClock = null; // { base, t0, duration }
  let lastTimeText = "";

  function q(sel) { return root ? root.querySelector(sel) : null; }
  function later(fn, ms) {
    const id = setTimeout(() => {
      const i = timers.indexOf(id);
      if (i >= 0) timers.splice(i, 1);
      if (alive) fn();
    }, ms);
    timers.push(id);
    return id;
  }
  function clearTimers() {
    while (timers.length) clearTimeout(timers.pop());
  }

  // ---------------- split-flap ----------------
  // Each tile keeps four faces: static top (new), static bottom (old while
  // flipping, new when settled), falling leaf (old top), unfolding leaf (new bottom).
  function makeFlap(el, build) {
    if (!el) return null;
    const f = {
      el: el,
      topNew: el.querySelector(".fc-static-top .fc-inner"),
      botStatic: el.querySelector(".fc-static-bot .fc-inner"),
      leafTop: el.querySelector(".fc-leaf-top"),
      leafBot: el.querySelector(".fc-leaf-bot"),
      key: null,
      value: null,
      prev: null,
      timer: 0,
    };
    for (const inner of [f.topNew, f.botStatic, f.leafTop.firstElementChild, f.leafBot.firstElementChild]) {
      inner.appendChild(build());
    }
    f.set = function (value, key, animate) {
      if (f.key === key) {
        // Same item, richer data (e.g. artwork arrived later): refresh in place.
        f.value = value;
        if (!f.timer) paintFlap(f, value, value);
        else paintFlap(f, value, f.prev);
        return;
      }
      const first = f.key === null;
      const prev = f.value;
      f.key = key;
      f.value = value;
      if (f.timer) { clearTimeout(f.timer); f.timer = 0; }
      f.el.classList.remove("is-flipping");
      if (first || !animate) {
        f.leafTop.hidden = true;
        f.leafBot.hidden = true;
        paintFlap(f, value, value);
        return;
      }
      f.prev = prev;
      paintFlap(f, value, prev);
      f.leafTop.hidden = false;
      f.leafBot.hidden = false;
      // restart the CSS animation
      void f.el.offsetWidth;
      f.el.classList.add("is-flipping");
      f.timer = setTimeout(() => {
        f.timer = 0;
        if (!alive) return;
        f.el.classList.remove("is-flipping");
        f.leafTop.hidden = true;
        f.leafBot.hidden = true;
        paintFlap(f, f.value, f.value);
      }, FLIP_MS);
    };
    return f;
  }

  function paintFlap(f, shown, bottom) {
    fillFace(f.topNew, shown);
    fillFace(f.leafBot.firstElementChild, shown);
    fillFace(f.botStatic, bottom);
    fillFace(f.leafTop.firstElementChild, bottom);
  }

  function fillFace(inner, v) {
    const face = inner ? inner.firstElementChild : null;
    if (!face || !v) return;
    if (v.kind === "art") {
      const img = face.querySelector("img");
      const ph = face.querySelector(".fc-art-ph");
      if (v.src) {
        if (img.getAttribute("src") !== v.src) img.src = v.src;
        img.hidden = false;
        ph.hidden = true;
      } else {
        img.hidden = true;
        img.removeAttribute("src");
        ph.hidden = false;
        ph.querySelector(".fc-art-sub").textContent = v.sub || "";
      }
      return;
    }
    const text = face.querySelector(".fc-plate-text") || face;
    text.textContent = v.text;
    const year = face.querySelector(".fc-plate-year");
    if (year) year.textContent = v.year || "";
  }

  function textFace(cls) {
    return function () {
      const d = document.createElement("div");
      d.className = cls;
      return d;
    };
  }
  function plateFace(withYear) {
    return function () {
      const d = document.createElement("div");
      d.className = "fc-plate-row";
      const t = document.createElement("span");
      t.className = "fc-plate-text";
      d.appendChild(t);
      if (withYear) {
        const y = document.createElement("span");
        y.className = "fc-plate-year";
        d.appendChild(y);
      }
      return d;
    };
  }
  function artFace() {
    const d = document.createElement("div");
    d.className = "fc-artface";
    const img = document.createElement("img");
    img.alt = "";
    img.hidden = true;
    img.addEventListener("error", () => { img.hidden = true; });
    const ph = document.createElement("div");
    ph.className = "fc-art-ph";
    ph.innerHTML = '<span class="fc-art-name">DISCPLAY</span><span class="fc-art-rule"></span><span class="fc-art-sub"></span>';
    d.appendChild(img);
    d.appendChild(ph);
    return d;
  }

  let flaps = {};

  // ---------------- wall clock ----------------
  function pad2(n) { return (n < 10 ? "0" : "") + n; }

  function tickWallClock() {
    if (!alive || !flaps.hh) return;
    const d = new Date();
    const hh = pad2(d.getHours());
    const mm = pad2(d.getMinutes());
    const wd = WEEKDAYS[d.getDay()];
    const mo = MONTHS[d.getMonth()];
    const dy = pad2(d.getDate());
    flaps.hh.set({ text: hh }, hh, true);
    flaps.mm.set({ text: mm }, mm, true);
    flaps.wd.set({ text: wd }, wd, true);
    flaps.mo.set({ text: mo }, mo, true);
    flaps.dy.set({ text: dy }, dy, true);
    const ap = q(".js-ampm");
    if (ap) ap.textContent = d.getHours() >= 12 ? "PM" : "AM";
  }

  // ---------------- mount / unmount ----------------
  function mount(stage, snapshot) {
    live = snapshot;
    alive = true;
    shownKey = null;
    painted = false;
    songClock = null;
    lastTimeText = "";
    stage.innerHTML = MARKUP;
    root = stage;
    flaps = {
      hh: makeFlap(q(".fc-hh"), textFace("fc-num")),
      mm: makeFlap(q(".fc-mm"), textFace("fc-num")),
      wd: makeFlap(q(".fc-cal-wd"), textFace("fc-caltext")),
      mo: makeFlap(q(".fc-cal-mo"), textFace("fc-caltext")),
      dy: makeFlap(q(".fc-cal-dy"), textFace("fc-caltext")),
      art: makeFlap(q(".js-art"), artFace),
      song: makeFlap(q(".js-song"), plateFace(false)),
      artist: makeFlap(q(".js-artist"), plateFace(true)),
    };
    const bars = q(".js-bars");
    if (bars) {
      for (let i = 0; i < BARS; i++) {
        const s = document.createElement("span");
        if (i % 4 === 0) s.className = "is-accent";
        bars.appendChild(s);
      }
    }
    showStandby(false);
    tickWallClock();
    clockTimer = setInterval(tickWallClock, 500);
    renderHistory();
    const hbox = q(".js-history");
    if (hbox) hbox.addEventListener("click", onHistoryClick);
    const fcStage = q(".fc-stage");
    if (typeof ResizeObserver === "function" && fcStage) {
      ro = new ResizeObserver(onResize);
      ro.observe(fcStage);
    }
    window.addEventListener("resize", onResize);
    raf = requestAnimationFrame(frame);
  }

  function unmount() {
    alive = false;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    if (clockTimer) clearInterval(clockTimer);
    clockTimer = 0;
    clearTimers();
    for (const k of Object.keys(flaps)) {
      if (flaps[k] && flaps[k].timer) clearTimeout(flaps[k].timer);
    }
    flaps = {};
    if (ro) { ro.disconnect(); ro = null; }
    window.removeEventListener("resize", onResize);
    root = null;
    live = null;
    shownKey = null;
    songClock = null;
  }

  // Long titles shrink a little (down to 60%) before the ellipsis is used.
  // Sizes come from the stage box measured by ResizeObserver / after layout,
  // never from an unstyled synchronous measurement in mount().
  function fitPlate(sel, baseCqh) {
    const stage = q(".fc-stage");
    const flap = q(sel);
    if (!stage || !flap) return;
    const sh = stage.clientHeight;
    if (!sh) return;
    const base = (sh * baseCqh) / 100;
    for (const row of flap.querySelectorAll(".fc-plate-row")) {
      row.style.fontSize = base + "px";
    }
    const rows = flap.querySelectorAll(".fc-static-top .fc-plate-row");
    const row = rows[0];
    if (!row) return;
    const text = row.querySelector(".fc-plate-text");
    if (!text || !text.clientWidth || text.scrollWidth <= text.clientWidth) return;
    const size = Math.max(base * 0.6, (base * text.clientWidth) / text.scrollWidth);
    for (const r of flap.querySelectorAll(".fc-plate-row")) r.style.fontSize = size + "px";
  }

  function fitAllText() {
    fitPlate(".js-song", 2.7);
    fitPlate(".js-artist", 2.0);
  }

  function onResize() {
    if (!alive) return;
    fitAllText();
  }

  // ---------------- history ----------------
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
      try { localStorage.setItem(HISTORY_KEY, JSON.stringify(list.slice(0, Math.ceil(list.length / 2)))); } catch (err) { /* ignore */ }
    }
  }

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
    const stayTop = at === 0;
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
      return Promise.resolve(api.copy_text(text)).then((r) => !!(r && r.ok), () => fallbackCopy(text));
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
    let pill = row.querySelector(".fc-copied");
    if (!pill) {
      pill = document.createElement("span");
      pill.className = "fc-copied";
      row.appendChild(pill);
    }
    pill.textContent = ok ? "COPIED" : "COPY FAILED";
    pill.classList.toggle("is-failed", !ok);
    row.classList.add("is-copied");
    clearTimeout(row._copiedTimer);
    row._copiedTimer = setTimeout(() => row.classList.remove("is-copied"), 1200);
  }

  function onHistoryClick(ev) {
    if (!isWindowMode()) return;
    const row = ev.target && ev.target.closest ? ev.target.closest(".fc-hrow") : null;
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
    const count = q(".js-history-count");
    if (count) count.textContent = list.length ? pad2(list.length) : "";
    if (!list.length) {
      const empty = document.createElement("div");
      empty.className = "fc-history-empty";
      empty.textContent = "No tracks detected yet";
      box.appendChild(empty);
      return;
    }
    for (const e of list) {
      const row = document.createElement("div");
      row.className = "fc-hrow" + (e.id === currentHistoryId ? " is-current" : "");
      row._copyText = historyCopyText(e);
      row.title = row._copyText;
      const thumb = document.createElement("div");
      thumb.className = "fc-hthumb";
      if (e.thumb) {
        const img = document.createElement("img");
        img.alt = "";
        img.src = e.thumb;
        img.addEventListener("error", () => { img.remove(); });
        thumb.appendChild(img);
      }
      const text = document.createElement("div");
      text.className = "fc-htext";
      const title = document.createElement("div");
      title.className = "fc-htitle";
      title.textContent = e.title || "Unknown title";
      const artist = document.createElement("div");
      artist.className = "fc-hartist";
      artist.textContent = e.artist || "\u00a0";
      text.appendChild(title);
      text.appendChild(artist);
      row.appendChild(thumb);
      row.appendChild(text);
      box.appendChild(row);
    }
  }

  // ---------------- song time ----------------
  function fmt(seconds) {
    seconds = Math.max(0, Math.floor(seconds));
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return pad2(m) + ":" + pad2(s);
  }

  function num(v) {
    const n = Number(v);
    return v === null || v === undefined || v === "" || !isFinite(n) ? null : n;
  }

  function startSongClock(track) {
    const offset = num(track.offset_s);
    const clip = num(track.clip_len_s);
    const duration = num(track.duration_s);
    songClock = {
      base: offset !== null ? offset + (clip !== null ? clip : 10) : 0,
      t0: Date.now(),
      duration: duration !== null && duration > 0 ? duration : null,
    };
    lastTimeText = "";
  }

  function tickSongClock() {
    const timeEl = q(".js-time");
    const totalEl = q(".js-time-total");
    const fill = q(".js-progress");
    if (!timeEl) return;
    let text = "--:--";
    let total = "";
    let pct = 0;
    if (songClock) {
      let pos = songClock.base + (Date.now() - songClock.t0) / 1000;
      if (songClock.duration !== null) pos = Math.min(pos, songClock.duration);
      text = fmt(pos);
      if (songClock.duration !== null) {
        total = "/ " + fmt(songClock.duration);
        pct = Math.max(0, Math.min(1, pos / songClock.duration)) * 100;
      }
    }
    const stamp = text + "|" + total + "|" + pct.toFixed(1);
    if (stamp === lastTimeText) return;
    lastTimeText = stamp;
    timeEl.textContent = text;
    if (totalEl) totalEl.textContent = total;
    if (fill) fill.style.width = pct.toFixed(1) + "%";
  }

  // ---------------- track states ----------------
  // animate=false on first paint so the page does not flip on load.
  function setNowPlaying(art, song, artist, key, animate) {
    if (!flaps.art) return;
    flaps.art.set(art, "art-" + key, animate);
    if (animate) {
      later(() => flaps.song && flaps.song.set(song, "song-" + key, true), 100);
      later(() => {
        if (!flaps.artist) return;
        flaps.artist.set(artist, "artist-" + key, true);
        fitAllText();
      }, 200);
      fitAllText();
    } else {
      flaps.song.set(song, "song-" + key, false);
      flaps.artist.set(artist, "artist-" + key, false);
      fitAllText();
    }
  }

  function showStandby(animate) {
    shownKey = null;
    painted = true;
    currentHistoryId = null;
    setNowPlaying(
      { kind: "art", src: "", sub: "WAITING FOR MUSIC" },
      { text: "Waiting for music" },
      { text: "\u00a0", year: "" },
      "__standby__",
      animate
    );
    songClock = null;
    renderHistory();
  }

  function showNoMatch(animate) {
    if (shownKey === "__nomatch__") return;
    const wasSomething = painted;
    painted = true;
    shownKey = "__nomatch__";
    currentHistoryId = null;
    setNowPlaying(
      { kind: "art", src: FALLBACK, sub: "" },
      { text: "Now Playing" },
      { text: "Unidentified track \u2014 press Space to retry", year: "" },
      "__nomatch__",
      animate && wasSomething
    );
    songClock = null;
    renderHistory();
  }

  function showTrack(track) {
    const key = track.key || ((track.artist || "") + "|" + (track.title || ""));
    if (key === shownKey) {
      // Same song: keep faces fresh (artwork can arrive after the match).
      setNowPlaying(
        { kind: "art", src: track.artwork || FALLBACK, sub: "" },
        { text: track.title || "Unknown title" },
        { text: track.artist || "\u00a0", year: track.year ? String(track.year) : "" },
        key,
        false
      );
      return;
    }
    const animate = painted; // first paint is still; later songs flip in
    painted = true;
    shownKey = key;
    setNowPlaying(
      { kind: "art", src: track.artwork || FALLBACK, sub: "" },
      { text: track.title || "Unknown title" },
      { text: track.artist || "\u00a0", year: track.year ? String(track.year) : "" },
      key,
      animate
    );
    startSongClock(track);
    currentHistoryId = trackId(track);
    addHistory(track);
  }

  function updateIndicators(state) {
    const st = q(".js-state");
    const txt = q(".js-state-text");
    if (!st || !txt) return;
    const auto = state.auto ? "AUTO-ID ON" : "AUTO-ID OFF";
    let parts;
    if (state.identifying) parts = ["IDENTIFYING\u2026", auto];
    else if (state.listening) parts = ["LISTENING", auto, state.no_match && !state.track ? "NO MATCH" : (state.track ? "MATCHED" : "LISTENING FOR MUSIC")];
    else parts = ["STANDBY", auto];
    if (!state.listening && !state.identifying) parts = ["STANDBY", auto];
    txt.textContent = parts.join(" \u00b7 ");
    st.classList.toggle("is-idle", !state.listening && !state.identifying);
  }

  function render(state) {
    if (!root || !state) return;
    const status = q(".js-status");
    if (status) {
      const s = String(state.status || "");
      // The state line already says the basics; only show extra host messages.
      status.textContent = /^(matched|idle|listening|no match|identifying\.{0,3}|identifying\u2026)$/i.test(s.trim()) ? "" : s;
    }
    if (state.no_match && !state.track) showNoMatch(true);
    else if (state.track) showTrack(state.track);
    else if (shownKey === "__nomatch__") showStandby(true);
    else if (!state.track && shownKey !== null && !state.listening) showStandby(true);
    updateIndicators(state);
    tickSongClock();
  }

  // ---------------- micro visualizer ----------------
  function frame() {
    if (!alive) return;
    const bands = (live && live.bands) || [];
    for (let i = 0; i < 32; i++) shownBands[i] += ((bands[i] || 0) - shownBands[i]) * 0.35;
    const bars = root ? root.querySelectorAll(".js-bars span") : [];
    for (let i = 0; i < bars.length; i++) {
      const a = shownBands[i * 2] || 0;
      const b = shownBands[i * 2 + 1] || 0;
      const v = Math.max(0, Math.min(1, Math.max(a, b)));
      bars[i].style.transform = "scaleY(" + (0.12 + 0.88 * v).toFixed(3) + ")";
    }
    raf = requestAnimationFrame(frame);
  }

  window.DISCPLAY_PACK = { mount: mount, unmount: unmount, render: render };
})();
