/* Sound Burger pack (AT-SB727 Yellow). The host runs this file only while active.
   mount(root, live) builds the stage. render(state) shows the song.
   unmount() stops the animation loop and the ResizeObserver.
   live.bands is the host's latest spectrum.

   Geometry follows Chanelle Moon's revised "DiscPlay · Sound Burger Theme"
   canvas on a 1600 x 900 stage: big 12-inch LP centred at (820, 450), compact
   yellow Sound Burger clamped over the spindle, clear nose window showing the
   album art as the spinning LP label, LCD on the black faceplate, ribbed tail
   with POWER / SPEED, and a tonearm whose stylus tracks inward with the song.
   Listening ON: the LP spins up to 33 1/3 RPM and the arm plays.
   Listening OFF: the LP coasts down with inertia and the arm parks to the right. */
(function () {
  "use strict";

  const FALLBACK = "themes/broadway/broadway_fallback_cover.jpg";
  const SVGNS = "http://www.w3.org/2000/svg";
  const XLINK = "http://www.w3.org/1999/xlink";

  // ---------- geometry (stage is 1600 x 900) ----------
  const CX = 820;
  const CY = 450;
  const VINYL_R = 338;
  const LABEL_R = 90;
  const NOSE_R = 118;
  const BODY_TOP = CY - NOSE_R; // 332
  const BODY_BOT = CY + NOSE_R; // 568
  const BODY_RIGHT = 1312;
  const TAIL_X = 1196;
  const WIN_R = 104;
  const PIVOT = { x: 1130, y: 556 };
  const ARM_L = 290; // pivot to stylus tip
  const R_OUT = 314; // lead-in groove radius
  const R_IN = 134; // run-out groove radius
  const PARK_ANGLE = 3; // degrees, arm lying to the right along the lower edge
  const TARGET_OMEGA = (100 / 3) * 6; // 33 1/3 rpm = 200 deg/s
  const COAST_RATE = 0.28;
  const SPINUP_TAU = 0.5;
  const ARM_TAU = 0.3;
  const EQ_BARS = 7;

  const SANS = "Segoe UI, Helvetica Neue, Helvetica, Arial, sans-serif";

  function bodyPath() {
    const rr = 14;
    return (
      "M" + CX + "," + BODY_TOP +
      " H" + (BODY_RIGHT - rr) +
      " A" + rr + "," + rr + " 0 0 1 " + BODY_RIGHT + "," + (BODY_TOP + rr) +
      " V" + (BODY_BOT - rr) +
      " A" + rr + "," + rr + " 0 0 1 " + (BODY_RIGHT - rr) + "," + BODY_BOT +
      " H" + CX +
      " A" + NOSE_R + "," + NOSE_R + " 0 0 1 " + CX + "," + BODY_TOP +
      " Z"
    );
  }

  function circlePath(cx, cy, r) {
    return (
      "M" + (cx + r) + "," + cy +
      " A" + r + "," + r + " 0 1 0 " + (cx - r) + "," + cy +
      " A" + r + "," + r + " 0 1 0 " + (cx + r) + "," + cy +
      " Z"
    );
  }

  // Angle (radians) of the pivot->stylus line that puts the stylus at groove radius r.
  function armAngleForRadius(r) {
    const dx = CX - PIVOT.x;
    const dy = CY - PIVOT.y;
    const d = Math.hypot(dx, dy);
    const base = Math.atan2(dy, dx);
    const c = Math.max(-1, Math.min(1, (d * d + ARM_L * ARM_L - r * r) / (2 * d * ARM_L)));
    const a = Math.acos(c);
    const cands = [base + a, base - a];
    for (const t of cands) {
      if (PIVOT.y + ARM_L * Math.sin(t) > CY) return t;
    }
    return cands[0];
  }

  function grooveRadius(progress) {
    const p = Math.max(0, Math.min(1, progress));
    return R_OUT + (R_IN - R_OUT) * p;
  }

  function groovesMarkup() {
    let s = "";
    let i = 0;
    for (let r = VINYL_R - 10; r >= LABEL_R + 8; r -= 7, i++) {
      const major = i % 4 === 0;
      s += '<circle cx="' + CX + '" cy="' + CY + '" r="' + r + '" fill="none" stroke="' +
        (major ? "#3C3C42" : "#2A2A2E") + '" stroke-width="' + (major ? 1.1 : 0.7) +
        '" opacity="' + (major ? 0.75 : 0.6) + '"/>';
    }
    return s;
  }

  function eqMarkup() {
    let s = "";
    for (let i = 0; i < EQ_BARS; i++) {
      s += '<rect class="js-eq" x="' + (1064 + i * 6) + '" y="529.5" width="3.5" height="2.5" rx="1" fill="#8FE3B8" opacity="0.35"/>';
    }
    return s;
  }

  const BP = bodyPath();

  const MARKUP = [
    '<div class="sb-viewport">',
    '  <div class="sb-stage">',
    '<svg class="sb-svg" viewBox="0 0 1600 900" width="100%" height="100%" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Sound Burger desktop theme">',
    "<defs>",
    '  <radialGradient id="sbDesk" cx="0.6" cy="0.45" r="0.8"><stop offset="0" stop-color="#2A2522"/><stop offset="1" stop-color="#1B1918"/></radialGradient>',
    '  <radialGradient id="sbVignette" cx="0.5" cy="0.5" r="0.75"><stop offset="0.6" stop-color="#100E0D" stop-opacity="0"/><stop offset="1" stop-color="#100E0D" stop-opacity="0.7"/></radialGradient>',
    '  <radialGradient id="sbVinyl" cx="0.42" cy="0.38" r="0.75"><stop offset="0" stop-color="#232326"/><stop offset="0.7" stop-color="#121214"/><stop offset="1" stop-color="#08080A"/></radialGradient>',
    '  <linearGradient id="sbSheen" x1="0" y1="0" x2="1" y2="1">',
    '    <stop offset="0" stop-color="#FFFFFF" stop-opacity="0"/><stop offset="0.36" stop-color="#FFFFFF" stop-opacity="0"/>',
    '    <stop offset="0.46" stop-color="#FFFFFF" stop-opacity="0.10"/><stop offset="0.52" stop-color="#FFFFFF" stop-opacity="0.03"/>',
    '    <stop offset="0.62" stop-color="#FFFFFF" stop-opacity="0.08"/><stop offset="0.7" stop-color="#FFFFFF" stop-opacity="0"/>',
    '    <stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/>',
    "  </linearGradient>",
    '  <linearGradient id="sbBody" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#F8D45A"/><stop offset="0.5" stop-color="#F2C230"/><stop offset="1" stop-color="#D9A71C"/></linearGradient>',
    '  <linearGradient id="sbFace" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2C2D30"/><stop offset="0.55" stop-color="#1B1C1E"/><stop offset="1" stop-color="#131416"/></linearGradient>',
    '  <linearGradient id="sbTrim" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#F4F5F6"/><stop offset="0.5" stop-color="#C9CCD1"/><stop offset="1" stop-color="#8A8E94"/></linearGradient>',
    '  <linearGradient id="sbChrome" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFFFFF"/><stop offset="0.45" stop-color="#D5D8DC"/><stop offset="1" stop-color="#8E9298"/></linearGradient>',
    '  <linearGradient id="sbLcd" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#12201A"/><stop offset="1" stop-color="#0C1411"/></linearGradient>',
    '  <linearGradient id="sbGlass" x1="0" y1="0" x2="1" y2="1">',
    '    <stop offset="0" stop-color="#DCEBF2" stop-opacity="0.20"/><stop offset="0.45" stop-color="#FFFFFF" stop-opacity="0.04"/>',
    '    <stop offset="0.62" stop-color="#FFFFFF" stop-opacity="0.13"/><stop offset="1" stop-color="#9FB6C2" stop-opacity="0.16"/>',
    "  </linearGradient>",
    '  <radialGradient id="sbBlankLabel" cx="0.5" cy="0.5" r="0.6"><stop offset="0" stop-color="#3A3422"/><stop offset="1" stop-color="#221E14"/></radialGradient>',
    '  <pattern id="sbGrain" width="1600" height="7" patternUnits="userSpaceOnUse"><rect width="1600" height="1" fill="#3A312B" opacity="0.35"/></pattern>',
    '  <pattern id="sbPixels" width="3" height="3" patternUnits="userSpaceOnUse"><rect width="3" height="1" fill="#000000" opacity="0.22"/><rect width="1" height="3" fill="#000000" opacity="0.14"/></pattern>',
    '  <pattern id="sbRibs" width="9" height="10" patternUnits="userSpaceOnUse"><rect width="2" height="10" fill="#000000" opacity="0.13"/><rect x="2" width="1" height="10" fill="#FFFFFF" opacity="0.18"/></pattern>',
    '  <pattern id="sbWeave" width="6" height="6" patternUnits="userSpaceOnUse"><rect width="6" height="6" fill="#141414"/><path d="M0 0 L6 6 M6 0 L0 6" stroke="#2C2C2C" stroke-width="1.2"/></pattern>',
    '  <filter id="sbShadow" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="16" stdDeviation="18" flood-color="#000000" flood-opacity="0.55"/></filter>',
    '  <filter id="sbSoftShadow" x="-30%" y="-30%" width="160%" height="170%"><feDropShadow dx="0" dy="10" stdDeviation="12" flood-color="#000000" flood-opacity="0.5"/></filter>',
    '  <clipPath id="sbWinClip"><circle cx="' + CX + '" cy="' + CY + '" r="' + WIN_R + '"/></clipPath>',
    '  <clipPath id="sbLcdClip"><rect x="934" y="362" width="240" height="178" rx="10"/></clipPath>',
    '  <clipPath id="sbLabelClip"><circle cx="' + CX + '" cy="' + CY + '" r="' + LABEL_R + '"/></clipPath>',
    '  <clipPath id="sbArtClip"><rect x="946" y="392" width="92" height="92" rx="5"/></clipPath>',
    '  <clipPath id="sbBodyClip"><path d="' + BP + '"/></clipPath>',
    "</defs>",

    "<!-- desk -->",
    '<rect width="1600" height="900" fill="url(#sbDesk)"/>',
    '<rect width="1600" height="900" fill="url(#sbGrain)"/>',
    '<rect width="1600" height="900" fill="url(#sbVignette)"/>',
    "<!-- left 25% stays quiet for the real desktop icons -->",

    "<!-- vinyl shadow -->",
    '<circle cx="' + (CX + 4) + '" cy="' + (CY + 22) + '" r="' + VINYL_R + '" fill="#000000" opacity="0.42" filter="url(#sbSoftShadow)"/>',

    "<!-- rotating record -->",
    '<g class="js-disc">',
    '  <circle cx="' + CX + '" cy="' + CY + '" r="' + VINYL_R + '" fill="url(#sbVinyl)"/>',
    '  <circle cx="' + CX + '" cy="' + CY + '" r="' + (VINYL_R - 2) + '" fill="none" stroke="#3A3A3E" stroke-width="1.5" opacity="0.7"/>',
    groovesMarkup(),
    '  <circle cx="' + CX + '" cy="' + CY + '" r="262" fill="none" stroke="#050506" stroke-width="3" opacity="0.8"/>',
    '  <circle cx="' + CX + '" cy="' + CY + '" r="200" fill="none" stroke="#050506" stroke-width="3" opacity="0.8"/>',
    '  <path d="M' + (CX + 300 * Math.cos(1.9)).toFixed(2) + " " + (CY + 300 * Math.sin(1.9)).toFixed(2) +
      " A300 300 0 0 1 " + (CX + 300 * Math.cos(2.4)).toFixed(2) + " " + (CY + 300 * Math.sin(2.4)).toFixed(2) +
      '" fill="none" stroke="#6A6A72" stroke-width="1.4" opacity="0.35"/>',
    '  <circle cx="' + (CX - 214) + '" cy="' + (CY - 120) + '" r="2.2" fill="#8A8A92" opacity="0.55"/>',
    '  <circle cx="' + (CX - 60) + '" cy="' + (CY + 290) + '" r="1.8" fill="#8A8A92" opacity="0.5"/>',
    "  <!-- label: the album art -->",
    '  <circle cx="' + CX + '" cy="' + CY + '" r="' + (LABEL_R + 4) + '" fill="#0B0B0C"/>',
    '  <g clip-path="url(#sbLabelClip)">',
    '    <circle cx="' + CX + '" cy="' + CY + '" r="' + LABEL_R + '" fill="url(#sbBlankLabel)"/>',
    '    <image class="js-label-img" x="' + (CX - LABEL_R) + '" y="' + (CY - LABEL_R) + '" width="' + (LABEL_R * 2) + '" height="' + (LABEL_R * 2) + '" preserveAspectRatio="xMidYMid slice" visibility="hidden"/>',
    '    <circle cx="' + CX + '" cy="' + CY + '" r="' + LABEL_R + '" fill="#000000" opacity="0.08"/>',
    "  </g>",
    '  <circle cx="' + CX + '" cy="' + CY + '" r="' + LABEL_R + '" fill="none" stroke="#E8E2D6" stroke-width="1.5" opacity="0.55"/>',
    '  <circle cx="' + CX + '" cy="' + CY + '" r="' + (LABEL_R - 6) + '" fill="none" stroke="#FFFFFF" stroke-width="0.8" opacity="0.3"/>',
    "</g>",

    "<!-- stationary sheen on exposed vinyl -->",
    '<circle cx="' + CX + '" cy="' + CY + '" r="' + VINYL_R + '" fill="url(#sbSheen)" pointer-events="none"/>',

    "<!-- carry strap loop -->",
    '<path d="M' + (BODY_RIGHT - 10) + " 372 C" + (BODY_RIGHT + 70) + " 372 " + (BODY_RIGHT + 70) + " 528 " + (BODY_RIGHT - 10) + ' 528" fill="none" stroke="#0E0E0E" stroke-width="20"/>',
    '<path d="M' + (BODY_RIGHT - 10) + " 372 C" + (BODY_RIGHT + 70) + " 372 " + (BODY_RIGHT + 70) + " 528 " + (BODY_RIGHT - 10) + ' 528" fill="none" stroke="url(#sbWeave)" stroke-width="16"/>',

    "<!-- chassis (yellow), with the clear nose window cut out -->",
    '<path d="' + BP + " " + circlePath(CX, CY, WIN_R) + '" fill-rule="evenodd" fill="url(#sbBody)" filter="url(#sbShadow)"/>',
    '<path d="' + BP + '" fill="none" stroke="#A87C0C" stroke-width="2"/>',
    '<g clip-path="url(#sbBodyClip)" pointer-events="none">',
    '  <rect x="' + (CX - NOSE_R) + '" y="' + (BODY_BOT - 12) + '" width="' + (BODY_RIGHT - CX + NOSE_R) + '" height="12" fill="#E2AE1E"/>',
    '  <rect x="' + (CX - NOSE_R) + '" y="' + (BODY_BOT - 13) + '" width="' + (BODY_RIGHT - CX + NOSE_R) + '" height="1.5" fill="#000000" opacity="0.18"/>',
    '  <rect x="' + (CX - NOSE_R) + '" y="' + BODY_TOP + '" width="' + (BODY_RIGHT - CX + NOSE_R) + '" height="3" fill="#FFFFFF" opacity="0.22"/>',
    "</g>",

    "<!-- transparent window in the nose -->",
    '<g clip-path="url(#sbWinClip)" pointer-events="none">',
    '  <circle cx="' + CX + '" cy="' + CY + '" r="' + WIN_R + '" fill="#1A2630" opacity="0.10"/>',
    '  <circle cx="' + CX + '" cy="' + CY + '" r="' + WIN_R + '" fill="url(#sbGlass)"/>',
    '  <circle cx="' + CX + '" cy="' + CY + '" r="' + VINYL_R + '" fill="url(#sbSheen)" opacity="0.8"/>',
    '  <path d="M' + (CX - 120) + " " + (CY + 110) + " L" + (CX - 20) + " " + (CY - 120) + " L" + (CX + 10) + " " + (CY - 120) + " L" + (CX - 90) + " " + (CY + 110) + ' Z" fill="#FFFFFF" opacity="0.08"/>',
    "</g>",
    '<circle cx="' + CX + '" cy="' + CY + '" r="' + (WIN_R + 5) + '" fill="none" stroke="#17181A" stroke-width="9"/>',
    '<circle cx="' + CX + '" cy="' + CY + '" r="' + WIN_R + '" fill="none" stroke="#000000" stroke-width="1.5" opacity="0.6"/>',
    '<path d="M' + CX + " " + (BODY_TOP + 7) + " A" + (NOSE_R - 7) + " " + (NOSE_R - 7) + " 0 0 0 " + CX + " " + (BODY_BOT - 7) + '" fill="none" stroke="#FFFFFF" stroke-width="1.5" opacity="0.25"/>',

    "<!-- spindle clamp tongue from the faceplate to the centre pin -->",
    '<path d="M' + (CX + WIN_R + 12) + " " + (CY - 19) + " H" + (CX + 4) + " A19 19 0 0 0 " + (CX + 4) + " " + (CY + 19) + " H" + (CX + WIN_R + 12) + ' Z" fill="url(#sbBody)" stroke="#17181A" stroke-width="5" stroke-linejoin="round"/>',
    '<path d="M' + (CX + WIN_R + 8) + " " + (CY - 13) + " H" + (CX + 6) + '" stroke="#FFFFFF" stroke-width="1.5" opacity="0.35"/>',
    '<circle cx="' + CX + '" cy="' + (CY + 2) + '" r="15" fill="#000000" opacity="0.35"/>',
    '<circle cx="' + CX + '" cy="' + CY + '" r="14" fill="url(#sbTrim)" stroke="#6E7278" stroke-width="1.2"/>',
    '<circle cx="' + CX + '" cy="' + CY + '" r="6" fill="#9EA2A8"/>',
    '<circle cx="' + (CX - 4) + '" cy="' + (CY - 4) + '" r="3" fill="#FFFFFF" opacity="0.75"/>',

    "<!-- matte black faceplate -->",
    '<rect x="912" y="' + (BODY_TOP + 1) + '" width="' + (TAIL_X - 912) + '" height="' + (BODY_BOT - BODY_TOP - 2) + '" fill="url(#sbFace)"/>',
    '<line x1="912" y1="' + (BODY_TOP + 1) + '" x2="912" y2="' + (BODY_BOT - 1) + '" stroke="#000000" stroke-width="1.5" opacity="0.6"/>',
    '<line x1="' + TAIL_X + '" y1="' + (BODY_TOP + 1) + '" x2="' + TAIL_X + '" y2="' + (BODY_BOT - 1) + '" stroke="#000000" stroke-width="1.5" opacity="0.6"/>',

    "<!-- LCD -->",
    '<rect x="928" y="356" width="252" height="190" rx="14" fill="#0B0C0D" stroke="#3A3C40" stroke-width="1.5"/>',
    '<g clip-path="url(#sbLcdClip)">',
    '  <rect x="934" y="362" width="240" height="178" fill="url(#sbLcd)"/>',
    '  <g clip-path="url(#sbArtClip)">',
    '    <rect x="946" y="392" width="92" height="92" fill="#16241E"/>',
    '    <image class="js-art-img" x="946" y="392" width="92" height="92" preserveAspectRatio="xMidYMid slice" visibility="hidden"/>',
    '    <g class="js-art-blank">',
    '      <circle cx="992" cy="438" r="26" fill="none" stroke="#3E5A4C" stroke-width="1.5"/>',
    '      <circle cx="992" cy="438" r="17" fill="none" stroke="#33493E" stroke-width="1"/>',
    '      <circle cx="992" cy="438" r="4" fill="#3E5A4C"/>',
    "    </g>",
    "  </g>",
    '  <rect x="946" y="392" width="92" height="92" rx="5" fill="none" stroke="#FFFFFF" stroke-width="1" opacity="0.18"/>',
    '  <circle class="js-dot" cx="951" cy="380" r="3.5" fill="#5A6B62"/>',
    '  <text class="js-state" x="960" y="384" font-family="' + SANS + '" font-size="10" letter-spacing="1.4" fill="#8FB8A4">STANDBY</text>',
    '  <foreignObject x="1050" y="390" width="122" height="98">',
    '    <div xmlns="http://www.w3.org/1999/xhtml" class="sb-meta js-meta is-idle">',
    '      <div class="sb-kicker js-kicker">SOUND BURGER</div>',
    '      <div class="sb-song js-song">Waiting for music</div>',
    '      <div class="sb-artist js-artist"></div>',
    "    </div>",
    "  </foreignObject>",
    '  <text class="js-sub" x="946" y="502" font-family="' + SANS + '" font-size="9.5" fill="#8FB8A4"></text>',
    '  <rect x="946" y="510" width="216" height="2.5" rx="1.25" fill="#FFFFFF" opacity="0.12"/>',
    '  <rect class="js-progress" x="946" y="510" width="0" height="2.5" rx="1.25" fill="#8FE3B8" opacity="0.85"/>',
    '  <text class="sb-mono js-time" x="946" y="532" font-size="11" fill="#8FB8A4">--:--</text>',
    eqMarkup(),
    '  <text class="sb-mono js-rpm" x="1162" y="532" text-anchor="end" font-size="11" fill="#8FB8A4">0.0 RPM</text>',
    '  <rect x="934" y="362" width="240" height="178" fill="url(#sbPixels)" pointer-events="none"/>',
    "</g>",
    '<text x="928" y="560" font-family="' + SANS + '" font-size="9" letter-spacing="2.6" fill="#8A8D92">SOUND BURGER &#183; DISCPLAY</text>',

    "<!-- tail: ribbed grip, screws, POWER and SPEED -->",
    '<rect x="' + (TAIL_X + 2) + '" y="' + (BODY_TOP + 2) + '" width="' + (BODY_RIGHT - TAIL_X - 4) + '" height="' + (BODY_BOT - BODY_TOP - 4) + '" fill="url(#sbRibs)"/>',
    '<circle cx="' + (BODY_RIGHT - 22) + '" cy="' + (BODY_TOP + 20) + '" r="4.5" fill="url(#sbTrim)" stroke="#6E7278" stroke-width="0.8"/>',
    '<line x1="' + (BODY_RIGHT - 25) + '" y1="' + (BODY_TOP + 20) + '" x2="' + (BODY_RIGHT - 19) + '" y2="' + (BODY_TOP + 20) + '" stroke="#55585D" stroke-width="1"/>',
    '<circle cx="' + (BODY_RIGHT - 22) + '" cy="' + (BODY_BOT - 20) + '" r="4.5" fill="url(#sbTrim)" stroke="#6E7278" stroke-width="0.8"/>',
    '<line x1="' + (BODY_RIGHT - 25) + '" y1="' + (BODY_BOT - 20) + '" x2="' + (BODY_RIGHT - 19) + '" y2="' + (BODY_BOT - 20) + '" stroke="#55585D" stroke-width="1"/>',
    "<g>",
    '  <rect x="1212" y="366" width="46" height="34" rx="6" fill="#000000" opacity="0.22"/>',
    '  <rect class="js-power-btn" x="1214" y="364" width="42" height="32" rx="5" fill="#D9D9D6" stroke="#8C8C88" stroke-width="1"/>',
    '  <circle class="js-power-led" cx="1235" cy="380" r="4" fill="#9A9A96"/>',
    '  <text x="1235" y="414" text-anchor="middle" font-family="' + SANS + '" font-size="9.5" letter-spacing="1.4" fill="#3A2C08">POWER</text>',
    "</g>",
    "<g>",
    '  <rect x="1214" y="446" width="42" height="32" rx="5" fill="#EDEDEB" stroke="#8C8C88" stroke-width="1"/>',
    '  <text x="1226" y="466" text-anchor="middle" font-family="' + SANS + '" font-size="11" font-weight="600" fill="#222">33</text>',
    '  <text x="1245" y="466" text-anchor="middle" font-family="' + SANS + '" font-size="11" fill="#888">45</text>',
    '  <text x="1235" y="496" text-anchor="middle" font-family="' + SANS + '" font-size="9.5" letter-spacing="1.4" fill="#3A2C08">SPEED</text>',
    "</g>",

    "<!-- tonearm rest -->",
    '<rect x="1240" y="' + (BODY_BOT - 4) + '" width="34" height="11" rx="3" fill="#1B1C1E" stroke="#8A8E94" stroke-width="1"/>',

    "<!-- tonearm: drawn pointing right from the pivot, rotated by the physics loop -->",
    '<g class="js-arm">',
    '  <line x1="' + (PIVOT.x - 26) + '" y1="' + (PIVOT.y + 4) + '" x2="' + (PIVOT.x + ARM_L - 30) + '" y2="' + (PIVOT.y + 4) + '" stroke="#000000" stroke-width="7" opacity="0.28" stroke-linecap="round"/>',
    '  <line x1="' + (PIVOT.x - 26) + '" y1="' + PIVOT.y + '" x2="' + (PIVOT.x + ARM_L - 34) + '" y2="' + PIVOT.y + '" stroke="url(#sbChrome)" stroke-width="6" stroke-linecap="round"/>',
    '  <line x1="' + (PIVOT.x - 22) + '" y1="' + (PIVOT.y - 1.6) + '" x2="' + (PIVOT.x + ARM_L - 36) + '" y2="' + (PIVOT.y - 1.6) + '" stroke="#FFFFFF" stroke-width="1.2" opacity="0.7" stroke-linecap="round"/>',
    '  <g transform="translate(' + (PIVOT.x + ARM_L - 36) + " " + PIVOT.y + ') rotate(22)">',
    '    <rect x="0" y="-8" width="34" height="16" rx="3" fill="#1E2023" stroke="#6E7278" stroke-width="1"/>',
    '    <line x1="6" y1="-4" x2="6" y2="4" stroke="#4A4D52" stroke-width="1"/>',
    '    <line x1="11" y1="-4" x2="11" y2="4" stroke="#4A4D52" stroke-width="1"/>',
    '    <circle cx="30" cy="0" r="2.6" fill="#F4F4F2" stroke="#9A9DA2" stroke-width="0.6"/>',
    "  </g>",
    "</g>",
    "<!-- pivot housing on the lower edge -->",
    '<circle cx="' + PIVOT.x + '" cy="' + (PIVOT.y + 2) + '" r="15" fill="#000000" opacity="0.3"/>',
    '<circle cx="' + PIVOT.x + '" cy="' + PIVOT.y + '" r="14" fill="#1E2023" stroke="url(#sbTrim)" stroke-width="2"/>',
    '<circle cx="' + PIVOT.x + '" cy="' + PIVOT.y + '" r="5" fill="#8E9298"/>',
    "</svg>",
    "  </div>",
    "</div>",
  ].join("\n");

  let root = null;
  let live = null;
  let alive = false;
  let raf = 0;
  let ro = null;
  let lastFrame = 0;
  let uiAcc = 0;

  let listening = false;
  let omega = 0; // deg/s
  let discAngle = 0;
  let armAngle = (PARK_ANGLE * Math.PI) / 180;

  let shownKey = null; // track key, "__nomatch__", or null for standby
  let songClock = null; // { base, t0, duration }
  let lastTimeText = "";
  let currentArt = null; // src shown on LCD + label, "" for blank
  const shownBands = new Array(32).fill(0);

  function q(sel) { return root ? root.querySelector(sel) : null; }

  function setImage(el, src) {
    if (!el) return;
    if (!src) {
      el.setAttribute("visibility", "hidden");
      el.removeAttribute("href");
      return;
    }
    el.setAttribute("href", src);
    el.setAttributeNS(XLINK, "xlink:href", src);
    el.setAttribute("visibility", "visible");
  }

  function setArt(src) {
    src = src || "";
    if (src === currentArt) return;
    currentArt = src;
    setImage(q(".js-art-img"), src);
    setImage(q(".js-label-img"), src);
    const blank = q(".js-art-blank");
    if (blank) blank.setAttribute("visibility", src ? "hidden" : "visible");
  }

  function setText(sel, text) {
    const el = q(sel);
    if (el && el.textContent !== text) el.textContent = text;
  }

  function setMeta(kicker, song, artist, idle) {
    setText(".js-kicker", kicker);
    setText(".js-song", song);
    setText(".js-artist", artist);
    const meta = q(".js-meta");
    if (meta) meta.classList.toggle("is-idle", !!idle);
    fitText();
  }

  // Long titles shrink a little before the two-line clamp adds an ellipsis.
  // Called from render and from the ResizeObserver, never measured in mount()
  // before the pack stylesheet has loaded.
  function fitText() {
    const meta = q(".js-meta");
    const song = q(".js-song");
    if (!meta || !song || !song.clientWidth) return;
    meta.classList.remove("is-small");
    if (song.scrollHeight > song.clientHeight + 1) meta.classList.add("is-small");
  }

  function onResize() {
    if (!alive) return;
    fitText();
  }

  // ---------------- song time ----------------
  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  function fmt(seconds) {
    seconds = Math.max(0, Math.floor(seconds));
    return pad2(Math.floor(seconds / 60)) + ":" + pad2(seconds % 60);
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
  function songPosition() {
    if (!songClock) return null;
    let pos = songClock.base + (Date.now() - songClock.t0) / 1000;
    if (songClock.duration !== null) pos = Math.min(pos, songClock.duration);
    return pos;
  }
  function songProgress() {
    const pos = songPosition();
    if (pos === null || !songClock || songClock.duration === null) return 0;
    return Math.max(0, Math.min(1, pos / songClock.duration));
  }
  function tickSongClock() {
    const timeEl = q(".js-time");
    const fill = q(".js-progress");
    if (!timeEl) return;
    let text = "--:--";
    let pct = 0;
    const pos = songPosition();
    if (pos !== null) {
      text = fmt(pos);
      if (songClock.duration !== null) {
        text += " / " + fmt(songClock.duration);
        pct = songProgress() * 216;
      }
    }
    const stamp = text + "|" + pct.toFixed(1);
    if (stamp === lastTimeText) return;
    lastTimeText = stamp;
    timeEl.textContent = text;
    if (fill) fill.setAttribute("width", pct.toFixed(1));
  }

  // ---------------- track states ----------------
  function subLine(track) {
    const parts = [];
    if (track.album) parts.push(String(track.album));
    if (track.year) parts.push(String(track.year));
    return parts.join(" \u00b7 ");
  }

  function showStandby() {
    shownKey = null;
    songClock = null;
    setArt("");
    setMeta("SOUND BURGER", "Waiting for music", "", true);
    setText(".js-sub", "");
  }

  function showNoMatch() {
    if (shownKey === "__nomatch__") return;
    shownKey = "__nomatch__";
    songClock = null;
    setArt(FALLBACK);
    setMeta("NOW PLAYING", "Now Playing", "Unidentified track", true);
    setText(".js-sub", "Press Space to retry");
  }

  function showTrack(track) {
    const key = track.key || ((track.artist || "") + "|" + (track.title || ""));
    const same = key === shownKey;
    shownKey = key;
    setArt(track.artwork || FALLBACK);
    setMeta("NOW PLAYING", track.title || "Unknown title", track.artist || "", false);
    setText(".js-sub", subLine(track));
    if (!same || !songClock) startSongClock(track);
  }

  function updateIndicators(state) {
    listening = !!state.listening;
    const moving = omega > 0.4;
    const auto = state.auto === false ? "AUTO-ID OFF" : "AUTO-ID ON";
    let text;
    if (state.identifying) text = "IDENTIFYING\u2026 \u00b7 " + auto;
    else if (state.listening) text = "LISTENING \u00b7 " + auto;
    else text = "STANDBY \u00b7 " + (moving ? "COASTING" : "STOPPED");
    setText(".js-state", text);
    const dot = q(".js-dot");
    if (dot) dot.setAttribute("fill", state.listening || state.identifying ? "#6FE3A0" : "#5A6B62");
    const led = q(".js-power-led");
    if (led) led.setAttribute("fill", listening ? "#3CCB74" : "#9A9A96");
    const btn = q(".js-power-btn");
    if (btn) btn.setAttribute("fill", listening ? "#F4F4F2" : "#D9D9D6");
  }

  function render(state) {
    if (!root || !state) return;
    if (state.no_match && !state.track) showNoMatch();
    else if (state.track) showTrack(state.track);
    else if (shownKey === "__nomatch__") showStandby();
    else if (!state.track && shownKey !== null && !state.listening) showStandby();
    else if (!state.track && shownKey === null && currentArt === null) showStandby();
    updateIndicators(state);
    tickSongClock();
  }

  // ---------------- mechanics ----------------
  function frame(now) {
    if (!alive) return;
    const dt = lastFrame ? Math.min(0.05, Math.max(0, (now - lastFrame) / 1000)) : 0;
    lastFrame = now;

    if (listening) {
      omega += (TARGET_OMEGA - omega) * (1 - Math.exp(-dt / SPINUP_TAU));
      if (TARGET_OMEGA - omega < 0.05) omega = TARGET_OMEGA;
    } else {
      omega *= Math.pow(COAST_RATE, dt);
      if (omega < 0.4) omega = 0;
    }
    discAngle = (discAngle + omega * dt) % 360;

    const park = (PARK_ANGLE * Math.PI) / 180;
    const armTarget = listening ? armAngleForRadius(grooveRadius(songProgress())) : park;
    armAngle += (armTarget - armAngle) * (1 - Math.exp(-dt / ARM_TAU));

    const disc = q(".js-disc");
    if (disc) disc.setAttribute("transform", "rotate(" + discAngle.toFixed(3) + " " + CX + " " + CY + ")");
    const arm = q(".js-arm");
    if (arm) arm.setAttribute("transform", "rotate(" + ((armAngle * 180) / Math.PI).toFixed(3) + " " + PIVOT.x + " " + PIVOT.y + ")");

    // live micro EQ on the LCD
    const bands = (live && live.bands) || [];
    for (let i = 0; i < 32; i++) shownBands[i] += ((bands[i] || 0) - shownBands[i]) * 0.35;
    const bars = root ? root.querySelectorAll(".js-eq") : [];
    const active = listening || omega > 0.4;
    for (let i = 0; i < bars.length; i++) {
      const a = shownBands[Math.floor((i * 32) / EQ_BARS)] || 0;
      const b = shownBands[Math.min(31, Math.floor((i * 32) / EQ_BARS) + 1)] || 0;
      const v = active ? Math.max(0, Math.min(1, Math.max(a, b))) : 0;
      const h = active ? 3 + 11 * v : 2.5;
      bars[i].setAttribute("height", h.toFixed(2));
      bars[i].setAttribute("y", (532 - h).toFixed(2));
      bars[i].setAttribute("opacity", active ? "0.9" : "0.35");
    }

    uiAcc += dt;
    if (uiAcc >= 0.1) {
      uiAcc = 0;
      setText(".js-rpm", (omega / 6).toFixed(1) + " RPM");
      if (!listening && shownKey === null) {
        // keep the STANDBY · COASTING / STOPPED wording in sync while coasting
        const st = q(".js-state");
        if (st && /^STANDBY/.test(st.textContent)) {
          st.textContent = "STANDBY \u00b7 " + (omega > 0.4 ? "COASTING" : "STOPPED");
        }
      }
      tickSongClock();
    }
    raf = requestAnimationFrame(frame);
  }

  // ---------------- mount / unmount ----------------
  function mount(stage, snapshot) {
    live = snapshot;
    alive = true;
    shownKey = null;
    songClock = null;
    lastTimeText = "";
    currentArt = null;
    listening = false;
    omega = 0;
    discAngle = 0;
    armAngle = (PARK_ANGLE * Math.PI) / 180;
    lastFrame = 0;
    uiAcc = 0;
    stage.innerHTML = MARKUP;
    root = stage;
    const arm = q(".js-arm");
    if (arm) arm.setAttribute("transform", "rotate(" + PARK_ANGLE + " " + PIVOT.x + " " + PIVOT.y + ")");
    showStandby();
    const sbStage = q(".sb-stage");
    if (typeof ResizeObserver === "function" && sbStage) {
      ro = new ResizeObserver(onResize);
      ro.observe(sbStage);
    }
    window.addEventListener("resize", onResize);
    raf = requestAnimationFrame(frame);
  }

  function unmount() {
    alive = false;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    if (ro) { ro.disconnect(); ro = null; }
    window.removeEventListener("resize", onResize);
    root = null;
    live = null;
    shownKey = null;
    songClock = null;
    currentArt = null;
  }

  window.DISCPLAY_PACK = { mount: mount, unmount: unmount, render: render };
})();
