/* DiscPlay host.
   The host owns the title bar, the Listen controls, and polling. A theme is a
   pack under themes/<id>/. The host asks Python for the installed list and then
   runs only the active pack's script. The pack assigns window.DISCPLAY_PACK:
     mount(root, live)   build its page into #stage; live.bands and live.wave update in place
     render(state)       song, artwork, and playback state
     unmount()           stop its animation
   A pack may include .js-status; the host writes a listen/identify error there
   until the next state poll. Animation lives in the pack. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const THEME_KEY = "discplay.theme";
  const CHROME_KEY = "discplay.chrome";

  const els = {
    listen: $("btn-listen"), identify: $("btn-identify"), auto: $("chk-auto"), device: $("device"),
    min: $("btn-min"), full: $("btn-full"), close: $("btn-close"),
    theme: $("theme"), chrome: $("chrome"), hotzone: $("top-hotzone"),
    controls: $("shared-controls"), stage: $("stage"),
  };

  let api = null;
  let listening = false;
  let themes = [];
  let defaultTheme = "";
  let savedTheme = "";
  let theme = "";
  let pack = null;
  let packCss = null;
  let packToken = 0;
  const live = { state: null, bands: [], wave: [] };

  let appMode = "window";
  let seenThemeRev = null;
  let seenConfigRev = null;
  let configTheme = "";
  let chromeHideTimer = null;

  function chromeMode() {
    return document.documentElement.getAttribute("data-chrome") === "autohide" ? "autohide" : "bar";
  }

  function parkControls() {
    const slot = $("slot-chrome");
    if (slot && els.controls && els.controls.parentElement !== slot) slot.appendChild(els.controls);
  }

  function placeControls(meta) {
    let slot = $("slot-chrome");
    if (meta && meta.controls === "stage") {
      const found = document.querySelector("#stage [data-slot='controls']");
      if (found) slot = found;
    }
    if (slot && els.controls && els.controls.parentElement !== slot) slot.appendChild(els.controls);
  }

  function showStageNote(text) {
    if (!els.stage) return;
    els.stage.textContent = "";
    const note = document.createElement("div");
    note.className = "stage-note";
    note.textContent = text;
    els.stage.appendChild(note);
  }

  function setStatus(text) {
    if (!els.stage) return;
    els.stage.querySelectorAll(".js-status").forEach((el) => { el.textContent = text; });
  }

  function unloadPack() {
    parkControls();
    if (pack && typeof pack.unmount === "function") {
      try { pack.unmount(); } catch (e) { console.error(e); }
    }
    pack = null;
    try { delete window.DISCPLAY_PACK; } catch (e) { /* ignore */ }
    if (els.stage) els.stage.textContent = "";
    if (packCss && packCss.parentNode) packCss.parentNode.removeChild(packCss);
    packCss = null;
  }

  function fillThemeSelect() {
    if (!els.theme) return;
    els.theme.innerHTML = "";
    for (const t of themes) {
      const o = document.createElement("option");
      o.value = t.id;
      o.textContent = t.label;
      els.theme.appendChild(o);
    }
    if (theme && themes.some((t) => t.id === theme)) els.theme.value = theme;
  }

  async function refreshThemes() {
    const res = await api.list_themes();
    themes = (res && res.themes) || [];
    defaultTheme = (res && res.default) || (themes[0] && themes[0].id) || "";
    savedTheme = (res && res.saved) || "";
    fillThemeSelect();
  }

  function resolveTheme(id) {
    return themes.find((t) => t.id === id) || themes.find((t) => t.id === defaultTheme) || themes[0] || null;
  }

  function reportTheme() {
    if (!api || !api.set_theme || !theme) return;
    try { api.set_theme(theme); } catch (e) { /* ignore */ }
  }

  function rememberTheme(meta) {
    try {
      localStorage.setItem(THEME_KEY, meta.id);
      localStorage.setItem(CHROME_KEY, meta.chrome === "autohide" ? "autohide" : "bar");
    } catch (e) { /* ignore */ }
  }

  async function applyTheme(id) {
    const token = ++packToken;
    const meta = resolveTheme(id);
    if (!meta) {
      unloadPack();
      theme = "";
      document.documentElement.removeAttribute("data-theme");
      showStageNote("No theme installed");
      return;
    }
    if (pack && theme === meta.id) {
      placeControls(meta);
      reportTheme();
      return;
    }

    unloadPack();
    if (token !== packToken) return;

    theme = meta.id;
    document.documentElement.setAttribute("data-theme", theme);
    document.documentElement.setAttribute("data-chrome", meta.chrome === "autohide" ? "autohide" : "bar");
    if (els.theme) els.theme.value = theme;
    if (meta.chrome !== "autohide") hideChrome(true);

    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = "themes/" + theme + "/theme.css";
    document.head.appendChild(link);
    packCss = link;

    let script = "";
    try {
      const res = await api.read_theme_script(theme);
      if (token !== packToken) return;
      if (!res || !res.ok || !res.script) throw new Error((res && res.error) || "unknown theme");
      script = res.script;
    } catch (e) {
      if (token !== packToken) return;
      console.error("DiscPlay theme failed to load", e);
      showStageNote("This theme could not start.");
      return;
    }

    let next = null;
    try {
      delete window.DISCPLAY_PACK;
      (new Function(script + "\n//# sourceURL=themes/" + theme + "/theme.js\n"))();
      next = window.DISCPLAY_PACK;
    } catch (e) {
      if (token !== packToken) return;
      console.error("DiscPlay theme failed to run", e);
      showStageNote("This theme could not start.");
      return;
    }
    if (token !== packToken) return;
    if (!next || typeof next.mount !== "function") {
      console.error("DiscPlay theme has no mount");
      showStageNote("This theme could not start.");
      return;
    }

    try {
      next.mount(els.stage, live);
    } catch (e) {
      if (token !== packToken) return;
      console.error("DiscPlay theme failed to mount", e);
      try { if (typeof next.unmount === "function") next.unmount(); } catch (err) { /* ignore */ }
      showStageNote("This theme could not start.");
      return;
    }
    if (token !== packToken) {
      try { if (typeof next.unmount === "function") next.unmount(); } catch (e) { /* ignore */ }
      return;
    }

    pack = next;
    await pushThemeConfig();
    placeControls(meta);
    rememberTheme(meta);
    reportTheme();
    if (live.state && typeof pack.render === "function") {
      try { pack.render(live.state); } catch (e) { console.error(e); }
    }
  }

  async function pushThemeConfig() {
    if (!api || !pack || !theme || !api.get_theme_config) return;
    const target = pack;
    try {
      const res = await api.get_theme_config(theme);
      if (target !== pack || !res || !res.ok) return;
      const cfg = res.config || {};
      configTheme = theme;
      window.DISCPLAY_THEME_CONFIG = cfg;
      if (typeof target.onConfig === "function") target.onConfig(cfg);
    } catch (e) { /* window closing */ }
  }

  // Theme Settings saved from the tray dialog: Python bumps theme_config_rev, the pack gets the new config live.
  window.setThemeConfig = function (cfg) {
    if (pack && typeof pack.onConfig === "function") {
      try { pack.onConfig(cfg || {}); } catch (e) { console.error(e); }
    }
  };

  function applyMode(mode) {
    appMode = mode === "desktop" ? "desktop" : "window";
    document.documentElement.setAttribute("data-mode", appMode);
    if (appMode === "desktop") hideChrome(true);
  }

  async function syncFromPython(st) {
    if (st.mode && st.mode !== appMode) applyMode(st.mode);
    if (typeof st.theme_rev === "number") {
      const changed = seenThemeRev !== null && st.theme_rev !== seenThemeRev;
      const trayBeforeFirstPoll = seenThemeRev === null && st.theme_rev > 0 && st.theme && st.theme !== theme;
      if (seenThemeRev === null) seenThemeRev = st.theme_rev;
      if (changed || trayBeforeFirstPoll) {
        seenThemeRev = st.theme_rev;
        await refreshThemes();
        if (st.theme && st.theme !== theme) await applyTheme(st.theme);
      }
    }
    if (typeof st.theme_config_rev === "number") {
      if (seenConfigRev === null) seenConfigRev = st.theme_config_rev;
      else if (st.theme_config_rev !== seenConfigRev) {
        seenConfigRev = st.theme_config_rev;
        await pushThemeConfig();
      }
    }
    if (st.device_id != null && els.device && els.device.options.length &&
        document.activeElement !== els.device && els.device.value !== String(st.device_id)) {
      const want = String(st.device_id);
      if (Array.from(els.device.options).some((o) => o.value === want)) els.device.value = want;
    }
  }

  function showChrome() {
    if (chromeMode() !== "autohide") return;
    if (chromeHideTimer) { clearTimeout(chromeHideTimer); chromeHideTimer = null; }
    els.chrome.classList.add("is-visible");
  }
  function hideChrome(now) {
    if (chromeHideTimer) { clearTimeout(chromeHideTimer); chromeHideTimer = null; }
    if (now) { els.chrome.classList.remove("is-visible"); return; }
    chromeHideTimer = setTimeout(() => {
      if (els.chrome.contains(document.activeElement) && document.activeElement !== document.body) return;
      els.chrome.classList.remove("is-visible");
    }, 450);
  }
  function wireChrome() {
    els.hotzone.addEventListener("mouseenter", showChrome);
    els.chrome.addEventListener("mouseenter", showChrome);
    els.chrome.addEventListener("mouseleave", () => { if (chromeMode() === "autohide") hideChrome(false); });
    els.chrome.addEventListener("focusout", () => { if (chromeMode() === "autohide") hideChrome(false); });
    window.addEventListener("mousemove", (e) => {
      if (chromeMode() !== "autohide" || appMode === "desktop") return;
      if (e.clientY <= 6) showChrome();
      else if (e.clientY > els.chrome.offsetHeight + 8 && !els.chrome.matches(":hover")) hideChrome(false);
    });
  }

  async function pollSpectrum() {
    if (!api) return;
    try {
      const s = await api.get_spectrum();
      if (s && Array.isArray(s.bands)) live.bands = s.bands;
      if (s && Array.isArray(s.wave)) live.wave = s.wave;
    } catch (e) { /* window closing */ }
  }

  async function pollState() {
    if (!api) return;
    try {
      const st = await api.get_state();
      listening = !!st.listening;
      live.state = st;
      await syncFromPython(st);
      els.listen.textContent = listening ? "Stop" : "Listen";
      els.listen.classList.toggle("is-on", listening);
      els.identify.disabled = !listening || !!st.identifying;
      els.auto.checked = !!st.auto;
      if (pack && typeof pack.render === "function") {
        try { pack.render(st); } catch (e) { console.error(e); }
      }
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
        if (r && !r.ok) setStatus("Audio error: " + r.error);
      }
      els.listen.blur();
      pollState();
    });
    els.device.addEventListener("change", async () => {
      if (listening) await api.start_listening(selectedDevice());
    });
    els.identify.addEventListener("click", async () => {
      const r = await api.identify_now();
      if (r && !r.ok) setStatus(r.error);
      els.identify.blur();
      pollState();
    });
    els.auto.addEventListener("change", () => api.set_auto_identify(els.auto.checked));
    els.min.addEventListener("click", () => api.minimize_window());
    els.full.addEventListener("click", () => api.toggle_fullscreen());
    els.close.addEventListener("click", () => api.close_window());
    els.theme.addEventListener("change", () => {
      applyTheme(els.theme.value);
      els.theme.blur();
    });
    window.addEventListener("keydown", (e) => {
      if (!api) return;
      if (e.key === "F11") { e.preventDefault(); api.toggle_fullscreen(); }
      if (e.key === " " && !isTypingTarget(e.target)) { e.preventDefault(); els.identify.click(); }
    });
  }

  async function init() {
    api = window.pywebview.api;
    wire();
    wireChrome();
    try { await loadDevices(); } catch (e) { console.error(e); }
    try {
      await refreshThemes();
      let saved = savedTheme || null;
      if (!saved) {
        try { saved = localStorage.getItem(THEME_KEY); } catch (e) { /* ignore */ }
      }
      await applyTheme(saved || defaultTheme);
    } catch (e) {
      console.error(e);
      showStageNote("This theme could not start.");
    }
    await pollState();
    setInterval(pollSpectrum, 33);
    setInterval(pollState, 500);
  }

  window.addEventListener("pywebviewready", init);
})();
