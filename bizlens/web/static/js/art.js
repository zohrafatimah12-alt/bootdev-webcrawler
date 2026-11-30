// Decorative product artwork, drawn in 1024px-reference coordinates.
// All strings here are constants; never pass user or crawled text into this file.
(() => {
  "use strict";

  const rect = (x, y, w, h, r, fill, extra = "") =>
    `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}" ${extra}/>`;
  const circle = (x, y, r, fill, extra = "") =>
    `<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" ${extra}/>`;
  const text = (x, y, s, size = 11, fill = "#e8eaff", extra = "") =>
    `<text x="${x}" y="${y}" font-size="${size}" fill="${fill}" ${extra}>${s}</text>`;
  const path = (d, stroke, width = 1, extra = "") =>
    `<path d="${d}" fill="none" stroke="${stroke}" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round" ${extra}/>`;
  const edge = (o = 0.22) => `stroke="rgba(175,195,255,${o})"`;
  const mid = 'text-anchor="middle"';

  const ICONS = {
    spark: "M0-7C1-2 2-1 7 0 2 1 1 2 0 7-1 2-2 1-7 0-2-1-1-2 0-7Z",
    doc: "M-5-7H2L6-3V7H-5ZM-2-1H3M-2 3H3",
    bolt: "M1-8L-5 1H0L-1 8L5-1H0Z",
    copy: "M-6-3H2V7H-6ZM-2-3V-7H6V3H2",
    wand: "M-6 6L3-3M5-7V-3M3-5H7M-4-6V-3M6 1V4",
    search: "M-1-6A5 5 0 1 0-1 4A5 5 0 1 0-1-6M3 3L7 7",
    chart: "M-6 6V0M0 6V-6M6 6V-2",
  };
  const icon = (name, x, y, scale = 1, color = "#fff", op = 1) =>
    `<g transform="translate(${x} ${y}) scale(${scale})" opacity="${op}">${path(ICONS[name], color, 1.3)}</g>`;

  const tile = (cx, cy, s, name, op = 1, tilt = 0) =>
    `<g opacity="${op}" transform="rotate(${tilt} ${cx} ${cy})">` +
    rect(cx - s / 2, cy - s / 2, s, s, 12, "rgba(90,115,215,.17)", edge()) +
    icon(name, cx, cy, 1.1, "#c8d0ff") + "</g>";

  const chip = (x, y, w, label, op = 1, name = "spark") =>
    `<g opacity="${op}">` + rect(x, y, w, 34, 11, "rgba(25,36,100,.85)", edge(0.3)) +
    rect(x + 4, y + 4, 26, 26, 8, "rgba(120,140,240,.16)", edge(0.2)) +
    icon(name, x + 17, y + 17, 0.8) + text(x + 40, y + 21, label, 10.5) + "</g>";

  const pinkTile = (cx, cy) =>
    circle(cx, cy, 34, "url(#a-pinkGlow)") +
    rect(cx - 23, cy - 23, 46, 46, 12, "url(#a-pink)", edge(0.55)) + icon("doc", cx, cy, 1.1);

  // The glowing central "lens" mark.
  const orb = (cx, cy, r, ring = "url(#a-ring)") =>
    circle(cx, cy, r * 1.9, "url(#a-blueGlow)") +
    circle(cx, cy, r, ring) + circle(cx, cy, r * 0.74, "#0a1358") +
    circle(cx, cy, r * 0.55, "url(#a-core)") +
    `<g transform="translate(${cx} ${cy}) scale(${r / 40})">` +
    circle(-3, -3, 10, "none", 'stroke="#fff" stroke-width="4"') +
    path("M5 5L13 13", "#fff", 5) + "</g>";

  const bars = (x, y, widths, gap = 9, fill = "rgba(185,195,255,.22)") =>
    widths.map((w, i) => rect(x, y + i * gap, w, 3.5, 2, fill)).join("");

  const dots = (x, y, w, h, op = 0.8) => rect(x, y, w, h, 0, "url(#a-dots)", `opacity="${op}"`);

  const stepper = (x, y, w, active) => {
    const step = w / 3;
    let out = path(`M${x} ${y}H${x + w}`, "rgba(185,195,255,.2)", 1.5) +
      path(`M${x} ${y}H${x + step * active + (active < 3 ? 34 : 0)}`, "url(#a-line)", 2);
    for (let i = 0; i < 4; i++) {
      const on = i <= active;
      out += circle(x + step * i, y, 8.5, on ? "#d6f6ff" : "#101852", edge(0.35)) +
        text(x + step * i, y + 3, i < active ? "✓" : `0${i + 1}`, 7.5, on ? "#12235f" : "#9aa3d6", mid);
    }
    return out;
  };

  const row = (y, x, w, color) =>
    rect(x, y, w, 27, 8, "rgba(60,80,170,.28)", edge(0.14)) +
    rect(x + 4, y + 4, 37, 19, 6, color) + bars(x + 49, y + 8, [w - 96, w - 130]) +
    text(x + w - 15, y + 18, "+", 13, "#b9c2f5", mid);

  const art = {
    "hero-map": () =>
      dots(130, 120, 170, 170, 0.55) +
      [[-8, 254, 92], [99, 262, 92], [235, 262, 92], [340, 254, 92]]
        .map(([x, y]) => rect(x, y, 90, 110, 14, "rgba(90,130,240,.12)", edge(0.12))).join("") +
      rect(99, 268, 228, 90, 14, "rgba(100,145,250,.2)", edge(0.2)) +
      chip(48, 31, 174, "Revenue streams", 0.4, "chart") + chip(231, 31, 180, "Customer groups", 0.4) +
      chip(-60, 85, 172, "Value proposition", 0.35) + chip(316, 85, 160, "Partners", 0.3) +
      path("M213 119V252", "#bfefff", 1.5) +
      path("M213 120C213 134 216 142 213 150", "#dffaff", 6, 'opacity=".55" filter="url(#a-soft)"') +
      chip(123, 85, 180, "How the company works") +
      tile(127, 175, 46, "doc", 0.6) + tile(308, 175, 46, "bolt", 0.6) +
      tile(45, 212, 46, "copy", 0.55) + tile(380, 212, 46, "copy", 0.55) +
      pinkTile(213, 168) + orb(213, 252, 32),

    "hero-assistant": () =>
      dots(95, 82, 240, 120, 0.75) +
      circle(34, 35, 6.5, "none", 'stroke="#fff" stroke-width="1.5"') + circle(34, 35, 2.8, "#fff") +
      text(47, 39, "BizLens AI", 12.5) +
      [350, 388].map((x) => rect(x - 16, 19, 32, 32, 10, "rgba(110,135,230,.2)", edge())).join("") +
      icon("copy", 350, 35, 0.75) + path("M384 31L392 39M392 31L384 39", "#fff", 1.4) +
      rect(-45, 93, 122, 50, 25, "rgba(40,62,145,.55)") + text(2, 122, "Overview", 12, "#7d89c4") +
      rect(348, 93, 120, 50, 25, "rgba(40,62,145,.55)") + text(369, 122, "Compare", 12, "#7d89c4") +
      rect(99, 89, 227, 58, 29, "rgba(120,220,255,.35)", 'filter="url(#a-soft)"') +
      rect(103, 93, 219, 50, 25, "#0a0f3e", 'stroke="#aee9ff" stroke-width="2.5"') +
      icon("wand", 132, 118, 1.05) + text(155, 123, "Find supporting evidence", 12.5) +
      path("M213 145V180", "#bff3ff", 3) +
      path("M213 146C213 168 224 176 240 178M213 146C213 168 202 176 186 178", "#9fe8ff", 1.5, 'opacity=".7"') +
      rect(80, 178, 264, 112, 15, "rgba(96,130,240,.32)", edge()) +
      text(101, 205, "Official pages come first. Each", 11.5, "#aeb8ee") +
      text(101, 219, "excerpt links back to its source.", 11.5, "#aeb8ee") +
      icon("search", 114, 246, 1.2, "#aeb8ee", 0.6) + bars(134, 242, [186, 140]) +
      rect(-50, 178, 105, 112, 15, "rgba(80,110,210,.17)") + bars(2, 207, [40, 32], 12) +
      rect(362, 178, 110, 112, 15, "rgba(80,110,210,.17)") + bars(383, 207, [60, 46], 12) +
      rect(20, 284, 384, 45, 14, "rgba(5,9,48,.94)", edge(0.3)) +
      orb(44, 306, 15) + text(73, 310, "Ask about a company", 10.5, "#aab2e2") +
      `<path d="M374 300L388 307L374 314L377 307Z" fill="#fff"/>`,

    "topic-map": () =>
      dots(130, 170, 190, 143, 0.85) +
      chip(-55, 108, 185, "Products and services", 0.45) + chip(318, 108, 165, "Target customers", 0.45) +
      path("M225 124V250", "#e8ecff", 1) +
      path("M225 251C170 251 110 262 59 238M225 251C280 251 340 262 391 238", "rgba(185,200,255,.3)") +
      chip(150, 90, 152, "What it does") + circle(225, 126, 3, "#0b104a", 'stroke="#fff"') +
      tile(128, 189, 52, "doc", 0.9, -12) + tile(319, 189, 52, "bolt", 0.9, 12) +
      tile(59, 238, 52, "copy", 0.7, 10) + tile(391, 238, 52, "copy", 0.7, -10) +
      pinkTile(225, 166) + circle(225, 194, 3, "#0b104a", 'stroke="#fff"') +
      `<path d="M244 164L269 172L257 176L253 188Z" fill="#ff8fd8"/>` + orb(225, 251, 47),

    "evidence-flow": () =>
      rect(65, 270, 320, 34, 14, "rgba(60,80,180,.22)", edge(0.12)) +
      rect(45, 101, 360, 178, 17, "rgba(40,48,130,.55)", edge(0.5)) +
      stepper(68, 124, 314, 1) +
      rect(60, 147, 330, 38, 13, "rgba(20,28,90,.65)") + text(142, 170, "Official pages", 10, "#d5daff", mid) +
      rect(228, 149, 160, 34, 12, "url(#a-button)") + text(308, 170, "✦  Verify excerpt", 10, "#fff", mid) +
      rect(60, 195, 330, 71, 13, "rgba(25,36,112,.75)", edge()) +
      text(75, 218, "Claim and source", 10) + text(366, 217, "•••", 11, "#c4caf5", mid) +
      row(229, 73, 303, "url(#a-pinkChip)"),

    "model-builder": () =>
      dots(0, 190, 240, 137, 0.7) +
      rect(27, 27, 241, 223, 17, "rgba(10,14,62,.72)", edge(0.55)) +
      rect(33, 33, 229, 217, 13, "none", edge(0.14)) +
      stepper(52, 52, 190, 0) + text(51, 92, "How the business works", 10.5) + text(245, 91, "•••", 11, "#c4caf5", mid) +
      rect(46, 104, 212, 32, 9, "rgba(50,66,150,.4)", edge(0.14)) + icon("spark", 62, 120, 0.8) +
      text(76, 124, "Creates value", 9.5) +
      rect(46, 143, 212, 85, 9, "url(#a-field)", edge(0.25)) + icon("wand", 61, 159, 0.65, "#b6bdf0") +
      text(73, 162, "Revenue, customers, costs…", 9, "#a9b0e0") + bars(57, 173, [180, 164, 112], 10) +
      rect(114, 194, 68, 23, 11, "#101650", edge(0.35)) + text(148, 209, "Next", 9.5, "#fff", mid),

    "swot-menu": () =>
      dots(70, 95, 215, 205, 0.9) +
      `<g transform="rotate(5 110 165)">` + rect(35, 90, 160, 152, 15, "rgba(32,44,112,.88)", edge(0.4)) +
      rect(48, 103, 62, 46, 10, "rgba(110,130,220,.2)") + rect(118, 103, 62, 46, 10, "rgba(110,130,220,.2)") +
      bars(48, 161, [105, 88, 100]) + rect(40, 197, 110, 36, 12, "url(#a-pinkChip)", 'opacity=".5"') +
      circle(58, 215, 8, "#12174e") + `<path d="M56 211L62 215L56 219Z" fill="#fff"/></g>` +
      rect(90, 128, 167, 157, 18, "rgba(12,17,70,.93)", edge(0.55)) +
      ["Strengths", "Weaknesses", "Opportunities", "Threats"].map((label, i) => {
        const y = 140 + i * 34;
        const on = i === 2;
        return rect(101, y, 144, 30, 11, on ? "url(#a-menu)" : "rgba(80,95,180,.17)") +
          text(114, y + 19, on ? `✦  ${label}` : label, 10, on ? "#fff" : "#9ea6d8");
      }).join(""),

    orbit: () =>
      circle(149, 150, 126, "none", edge(0.13)) + circle(149, 150, 90, "rgba(70,90,200,.07)", edge(0.2)) +
      circle(149, 150, 62, "rgba(70,90,200,.1)", edge(0.16)) + orb(149, 150, 48, "url(#a-pinkRing)") +
      [[52, 75, 25, "bolt", "url(#a-pink)"], [241, 77, 18, "doc", "#17327f"],
       [47, 214, 18, "copy", "#44205f"], [255, 214, 21, "search", "#1c47a8"]]
        .map(([x, y, r, name, fill]) => circle(x, y, r, fill, edge(0.3)) + icon(name, x, y, r > 20 ? 1.1 : 0.85)).join(""),

    sources: () => {
      let out = rect(465, 56, 349, 426, 24, "url(#a-panel)", edge(0.5)) + stepper(503, 93, 271, 1) +
        rect(492, 125, 295, 330, 18, "rgba(16,18,72,.62)", edge(0.35)) +
        rect(504, 141, 271, 44, 13, "rgba(25,28,92,.7)") + text(569, 167, "Official pages", 10, "#d5daff", mid) +
        rect(641, 144, 131, 38, 13, "url(#a-menu)") + text(706, 167, "✦  Find sources", 10, "#fff", mid) +
        rect(504, 197, 272, 52, 12, "url(#a-pinkChip)", 'opacity=".72"') +
        circle(535, 223, 17, "rgba(30,20,90,.55)", 'stroke="#fff" stroke-width="2"') +
        icon("search", 535, 223, 1) + bars(565, 217, [140, 98], 10, "rgba(255,255,255,.45)") +
        rect(734, 207, 32, 32, 9, "rgba(255,255,255,.14)") + text(750, 229, "+", 17, "#fff", mid) +
        rect(504, 258, 272, 182, 14, "rgba(18,36,120,.92)", edge(0.4)) + text(519, 281, "From the web", 10);
      ["#ffd3f6", "#a8e6ff", "#ffd3f6", "#a8e6ff"].forEach((c, i) => { out += row(293 + i * 36, 517, 247, c); });
      out += rect(832, 57, 230, 224, 20, "rgba(54,62,148,.75)", edge(0.4)) +
        rect(857, 82, 220, 62, 14, "#0b1048", 'stroke="#a9eaff" stroke-width="3"') +
        icon("wand", 885, 114, 1.2) + text(908, 119, "Find evidence", 13) +
        path("M940 146V178", "#c8f5ff", 3) +
        rect(854, 168, 190, 106, 12, "rgba(100,112,190,.3)") +
        text(871, 193, "Matching excerpts appear", 10, "#c3c8ee") + text(871, 206, "beside each claim", 10, "#c3c8ee") +
        icon("search", 882, 231, 1.2, "#c3c8ee", 0.7) + bars(902, 227, [130, 100]) +
        icon("search", 882, 260, 1.2, "#c3c8ee", 0.7) + bars(902, 256, [130, 100]) +
        rect(832, 311, 230, 171, 18, "rgba(14,18,70,.82)", edge(0.45)) +
        rect(845, 323, 220, 45, 14, "rgba(20,28,92,.9)", edge(0.25)) + orb(868, 346, 17, "url(#a-pinkRing)") +
        text(897, 350, "Source list", 10);
      [380, 428].forEach((y) => {
        out += rect(845, y, 220, 42, 11, "rgba(30,42,112,.6)", edge(0.2)) +
          icon("doc", 866, y + 21, 1.2, "#c3c8ee", 0.7) + bars(886, y + 15, [135, 105], 10);
      });
      return out;
    },

    lens: () =>
      dots(0, 0, 250, 150, 0.45) + circle(160, 56, 30, "none", 'stroke="#fff" stroke-width="7" opacity=".9"') +
      path("M182 78L210 106", "#fff", 10, 'opacity=".9"') + path("M147 56L157 66L175 46", "#fff", 5),
  };

  // Shared gradients live in one off-screen SVG.
  const stops = (list) => list.map(([o, c, a = 1]) => `<stop offset="${o}" stop-color="${c}" stop-opacity="${a}"/>`).join("");
  const linear = (id, list, x2 = 1, y2 = 0) =>
    `<linearGradient id="a-${id}" x1="0" y1="0" x2="${x2}" y2="${y2}">${stops(list)}</linearGradient>`;
  const radial = (id, list) => `<radialGradient id="a-${id}">${stops(list)}</radialGradient>`;
  const userLine = `<linearGradient id="a-line" gradientUnits="userSpaceOnUse" x1="50" y1="0" x2="780" y2="0">${stops([[0, "#d8f8ff"], [1, "#6fb4ff"]])}</linearGradient>`;

  const defs =
    linear("pink", [[0, "#f59be8"], [0.5, "#9c3fb0"], [1, "#35155e"]], 1, 1) +
    linear("pinkChip", [[0, "#ffd9fb"], [1, "#c27ee8"]]) +
    linear("button", [[0, "#2a1d66"], [0.55, "#2860d8"], [1, "#d6fbff"]]) +
    linear("menu", [[0, "#2c1a66"], [0.6, "#7a50b8"], [1, "#e9b4f4"]]) +
    linear("field", [[0, "#512878", 0.8], [1, "#17236a", 0.8]], 1, 1) +
    linear("panel", [[0, "#2c235f"], [0.55, "#171755"], [1, "#8d62bd"]], 1, 0.35) +
    linear("ring", [[0, "#e8fdff"], [0.45, "#4b8dff"], [1, "#15226a"]], 1, 1) +
    linear("pinkRing", [[0, "#ff72c8"], [0.5, "#44246f"], [1, "#9fe4ff"]], 1, 0.4) +
    radial("core", [[0, "#7fd4ff"], [0.55, "#2457c8"], [1, "#0b1558"]]) +
    radial("blueGlow", [[0, "#3f8dff", 0.8], [1, "#3f8dff", 0]]) +
    radial("pinkGlow", [[0, "#f064e0", 0.75], [1, "#f064e0", 0]]) + userLine +
    `<pattern id="a-dots" width="7" height="7" patternUnits="userSpaceOnUse">${circle(2, 2, 0.9, "#7f9cff")}</pattern>` +
    `<mask id="a-fade" maskContentUnits="objectBoundingBox"><rect width="1" height="1" fill="url(#a-fadeGrad)"/></mask>` +
    radial("fadeGrad", [[0, "#fff"], [1, "#000"]]) +
    `<filter id="a-soft" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="4"/></filter>`;

  document.body.insertAdjacentHTML(
    "afterbegin",
    `<svg width="0" height="0" aria-hidden="true" style="position:absolute"><defs>${defs}</defs></svg>`
  );

  document.querySelectorAll("svg[data-art]").forEach((svg) => {
    const draw = art[svg.dataset.art];
    // Dot fields fade out towards their edges.
    if (draw) svg.innerHTML = draw().replaceAll('fill="url(#a-dots)"', 'fill="url(#a-dots)" mask="url(#a-fade)"');
  });

  // Light beam running from the "Get started" button into the source panels.
  const beam = document.querySelector(".sources-beam");
  if (beam) {
    beam.innerHTML =
      `<defs>${linear("sbeam", [[0, "#f3a8f4", 0.1], [0.25, "#e7c4ff"], [0.65, "#bff4ff"], [1, "#2f74ff", 0.15]])}</defs>` +
      `<path d="M168 322C300 316 390 300 480 215V455C390 350 300 338 168 332Z" fill="url(#a-sbeam)" filter="url(#a-soft)" opacity=".95"/>` +
      `<path d="M168 325C320 322 420 305 500 262V400C420 336 320 330 168 329Z" fill="#fff" opacity=".7" filter="url(#a-soft)"/>`;
  }
})();
