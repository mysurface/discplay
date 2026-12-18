/* DiscPlay theme registry.
   To add a theme: add an entry here, add a ".theme-view[data-view=\"<id>\"]" block in
   index.html, and add its CSS under html[data-theme="<id>"]. Optional hooks:
   draw(ctx, w, h, viz)  - custom visualizer for <canvas data-viz="<id>"> (see app.js). */
(function () {
  "use strict";
  window.DISCPLAY_THEMES = [
    { id: "broadway", label: "Broadway (Real Photo)", canvas: "bw-viz" },
    { id: "hifi", label: "Hi-Fi (original)", canvas: "viz" },
  ];
  window.DISCPLAY_DEFAULT_THEME = "broadway";
  window.DISCPLAY_THEME_KEY = "discplay.theme";
})();
