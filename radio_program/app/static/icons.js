const SVG_NS = "http://www.w3.org/2000/svg";

export function svgNode(tag, attrs = {}, children = []) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, val] of Object.entries(attrs)) {
    node.setAttribute(key, String(val));
  }
  for (const child of children) {
    node.appendChild(child);
  }
  return node;
}

export function makeIconSvg(
  children,
  width = 18,
  height = 18,
  extraAttrs = {}
) {
  return svgNode(
    "svg",
    {
      viewBox: "0 0 24 24",
      width,
      height,
      fill: "currentColor",
      "aria-hidden": "true",
      ...extraAttrs,
    },
    children
  );
}

export function playIcon() {
  const d =
    "M8 5.14v13.72a1 1 0 0 0 1.52.85l10.86-6.86a1 1 0 0 0 0-1.7L" +
    "9.52 4.29A1 1 0 0 0 8 5.14Z";
  return makeIconSvg([svgNode("path", { d })]);
}

export function pauseIcon() {
  return makeIconSvg([
    svgNode("rect", { x: 6, y: 5, width: 4, height: 14, rx: 1 }),
    svgNode("rect", { x: 14, y: 5, width: 4, height: 14, rx: 1 }),
  ]);
}

export function castIcon(active) {
  const frameD =
    "M21 3H3c-1.1 0-2 .9-2 2v3h2V5h18v14h-7v2h7c1.1 0 2-.9 2-2V5" +
    "c0-1.1-.9-2-2-2z";
  const arc1 = "M1 18v3h3c0-1.66-1.34-3-3-3z";
  const arc2 = "M1 14v2c2.76 0 5 2.24 5 5h2c0-3.87-3.13-7-7-7z";
  const arc3 = "M1 10v2c4.97 0 9 4.03 9 9h2c0-6.08-4.93-11-11-11z";
  const paths = [frameD, arc1, arc2, arc3];
  if (active) {
    paths.push("M5 7v1.63c3.96 1.28 7.09 4.41 8.37 8.37H19V7H5z");
  }
  return makeIconSvg(paths.map((d) => svgNode("path", { d })));
}

export function flagIcon(lang) {
  const children =
    lang === "en"
      ? [
          svgNode("rect", {
            x: 0,
            y: 0,
            width: 24,
            height: 16,
            fill: "#012169",
          }),
          svgNode("path", {
            d: "M0 0L24 16M24 0L0 16",
            stroke: "#FFFFFF",
            "stroke-width": 3.2,
          }),
          svgNode("path", {
            d: "M0 0L24 16M24 0L0 16",
            stroke: "#C8102E",
            "stroke-width": 1.4,
          }),
          svgNode("path", {
            d: "M12 0V16M0 8H24",
            stroke: "#FFFFFF",
            "stroke-width": 5.2,
          }),
          svgNode("path", {
            d: "M12 0V16M0 8H24",
            stroke: "#C8102E",
            "stroke-width": 3,
          }),
        ]
      : [
          svgNode("rect", {
            x: 0,
            y: 0,
            width: 24,
            height: 5.34,
            fill: "#111827",
          }),
          svgNode("rect", {
            x: 0,
            y: 5.33,
            width: 24,
            height: 5.34,
            fill: "#DD0000",
          }),
          svgNode("rect", {
            x: 0,
            y: 10.67,
            width: 24,
            height: 5.33,
            fill: "#FFCE00",
          }),
        ];
  return svgNode(
    "svg",
    {
      viewBox: "0 0 24 16",
      width: 22,
      height: 15,
      class: "flag-svg",
      "aria-hidden": "true",
    },
    children
  );
}

export function queueIcon() {
  const d =
    "M15 6H3v2h12V6zm0 4H3v2h12v-2zM3 16h8v-2H3v2z" +
    "M17 6v8.18c-.31-.11-.65-.18-1-.18-1.66 0-3 1.34-3 3s1.34 3 " +
    "3 3 3-1.34 3-3V8h3V6h-5z";
  return makeIconSvg([svgNode("path", { d })]);
}

export function settingsIcon() {
  const d =
    "M19.14 12.94c.04-.31.06-.63.06-.94s-.02-.63-.06-.94l2.03-1.58a.49" +
    ".49 0 0 0 .12-.61l-1.92-3.32a.49.49 0 0 0-.59-.22l-2.39.96a7.1 7.1 " +
    "0 0 0-1.62-.94l-.36-2.54a.48.48 0 0 0-.48-.41h-3.84a.48.48 0 0 0-.47" +
    ".41l-.36 2.54a7.4 7.4 0 0 0-1.62.94l-2.39-.96a.49.49 0 0 0-.59.22L" +
    "2.74 8.87a.48.48 0 0 0 .12.61l2.03 1.58c-.04.31-.06.63-.06.94s.02" +
    ".63.06.94l-2.03 1.58a.49.49 0 0 0-.12.61l1.92 3.32c.12.22.37.29.59" +
    ".22l2.39-.96c.5.38 1.04.7 1.62.94l.36 2.54c.05.24.25.41.48.41h3.84" +
    "c.24 0 .44-.17.47-.41l.36-2.54c.58-.24 1.12-.56 1.62-.94l2.39.96c" +
    ".22.08.47 0 .59-.22l1.92-3.32a.49.49 0 0 0-.12-.61l-2.01-1.58zM12 " +
    "15.6A3.6 3.6 0 1 1 12 8.4a3.6 3.6 0 0 1 0 7.2z";
  return makeIconSvg([svgNode("path", { d })]);
}

export function importIcon() {
  const d =
    "M5 20h14v-2H5v2zm7-14v8.17l-2.59-2.58L8 13l4 4 4-4-1.41-1.41" +
    "L13 14.17V6h-2z";
  return makeIconSvg([svgNode("path", { d })]);
}

export function exportIcon() {
  const d = "M5 20h14v-2H5v2zm0-10h4v6h6v-6h4l-7-7-7 7z";
  return makeIconSvg([svgNode("path", { d })]);
}

export function radioIcon() {
  const d =
    "M3.24 6.15C2.51 6.43 2 7.17 2 8v12c0 1.1.89 2 2 2h16c1.11 0 " +
    "2-.9 2-2V8c0-1.11-.89-2-2-2H8.3l8.26-3.34L15.88 1 3.24 6.15z" +
    "M7 20c-1.66 0-3-1.34-3-3s1.34-3 3-3 3 1.34 3 3-1.34 3-3 3z" +
    "m13-8h-2v-2h-2v2H4V8h16v4z";
  return makeIconSvg([svgNode("path", { d })]);
}

export function contentIcon() {
  const d =
    "M3 17v2h6v-2H3zM3 5v2h10V5H3zm10 16v-2h8v-2h-8v-2h-2v6h2z" +
    "M7 9v2H3v2h4v2h2V9H7zm14 4v-2H11v2h10zm-6-4h2V7h4V5h-4V3h-2v6z";
  return makeIconSvg([svgNode("path", { d })]);
}

export function sourcesIcon() {
  const d =
    "M20 2H8c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h12c1.1 0 2-.9 " +
    "2-2V4c0-1.1-.9-2-2-2zm-2 5h-3v5.5a2.5 2.5 0 0 1-5 0 2.5 " +
    "2.5 0 0 1 2.5-2.5c.57 0 1.08.19 1.5.51V5h4v2zM4 6H2v14c0 " +
    "1.1.9 2 2 2h14v-2H4V6z";
  return makeIconSvg([svgNode("path", { d })]);
}

export function musicNoteIcon() {
  const d =
    "M12 3v10.55A4 4 0 1 0 14 17V7h4V3h-6z";
  return makeIconSvg([svgNode("path", { d })]);
}
