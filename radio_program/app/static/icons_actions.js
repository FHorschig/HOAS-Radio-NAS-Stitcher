import { el } from "./dom.js";
import { makeIconSvg, svgNode } from "./icons.js";

export function cardIconBtn(svg, label, onClick, cls = "header-icon-btn") {
  return el(
    "button",
    { className: cls, title: label, "aria-label": label, onClick },
    [svg]
  );
}

function pathIcon(d) {
  return makeIconSvg([svgNode("path", { d })]);
}

export function addIcon() {
  return pathIcon("M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z");
}

export function closeIcon() {
  return pathIcon(
    "M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 " +
      "5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z"
  );
}

export function editIcon() {
  return pathIcon(
    "M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04" +
      "a.996.996 0 0 0 0-1.41l-2.34-2.34a.996.996 0 0 0-1.41 0" +
      "l-1.83 1.83 3.75 3.75 1.83-1.83z"
  );
}

export function deleteIcon() {
  return pathIcon(
    "M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12z" +
      "M19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"
  );
}

export function saveIcon() {
  return pathIcon(
    "M17 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14c1.1 0 2-.9 2-2V7" +
      "l-4-4zm-5 16c-1.66 0-3-1.34-3-3s1.34-3 3-3 3 1.34 3 3-1.34 3-3 3z" +
      "m3-10H5V5h10v4z"
  );
}

export function backIcon() {
  return pathIcon(
    "M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z"
  );
}

export function refreshIcon() {
  return pathIcon(
    "M17.65 6.35A7.958 7.958 0 0 0 12 4c-4.42 0-7.99 3.58-7.99 8" +
      "s3.57 8 7.99 8c3.73 0 6.84-2.55 7.73-6h-2.08A5.99 5.99 0 0 1 12 18" +
      "c-3.31 0-6-2.69-6-6s2.69-6 6-6c1.66 0 3.14.69 4.22 1.78L13 11h7V4" +
      "l-2.35 2.35z"
  );
}

export function shuffleIcon() {
  return pathIcon(
    "M10.59 9.17L5.41 4 4 5.41l5.17 5.17 1.42-1.41z" +
      "M14.5 4l2.04 2.04L4 18.59 5.41 20 17.96 7.46 20 9.5V4h-5.5z" +
      "m.33 9.41l-1.41 1.41 3.13 3.13L14.5 20H20v-5.5l-2.04 2.04-3.13-3.13z"
  );
}

export function restoreIcon() {
  return pathIcon(
    "M13 3a9 9 0 0 0-9 9H1l3.89 3.89.07.14L9 12H6c0-3.87 3.13-7 7-7" +
      "s7 3.13 7 7-3.13 7-7 7c-1.93 0-3.68-.79-4.94-2.06l-1.42 1.42" +
      "A8.954 8.954 0 0 0 13 21a9 9 0 0 0 0-18zm-1 5v5l4.28 2.54.72-1.21" +
      "-3.5-2.08V8H12z"
  );
}

export function skipNextIcon() {
  return pathIcon("M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z");
}

export function fastForwardIcon() {
  return pathIcon("M4 18l8.5-6L4 6v12zm9-12v12l8.5-6L13 6z");
}

export function checkIcon() {
  return pathIcon("M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z");
}

export function checkCircleIcon() {
  return pathIcon(
    "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2z" +
      "m-2 15l-5-5 1.41-1.41L10 14.17l7.59-7.59L19 8l-9 9z"
  );
}

export function playlistAddIcon() {
  return pathIcon(
    "M14 10H2v2h12v-2zm0-4H2v2h12V6zm4 8v-4h-2v4h-4v2h4v4h2v-4h4v-2h-4z" +
      "M2 16h8v-2H2v2z"
  );
}

export function scheduleIcon() {
  return pathIcon(
    "M11.99 2C6.47 2 2 6.48 2 12s4.47 10 9.99 10C17.52 22 22 17.52 22 12" +
      "S17.52 2 11.99 2zM12 20c-4.42 0-8-3.58-8-8s3.58-8 8-8 8 3.58 8 8" +
      "-3.58 8-8 8zm.5-13H11v6l5.25 3.15.75-1.23-4.5-2.67z"
  );
}

export function downloadIcon() {
  return pathIcon("M19 9h-4V3H9v6H5l7 7 7-7zM5 18v2h14v-2H5z");
}

export function unfoldMoreIcon() {
  return pathIcon(
    "M12 5.83L15.17 9l1.41-1.41L12 3 7.41 7.59 8.83 9 12 5.83z" +
      "m0 12.34L8.83 15l-1.41 1.41L12 21l4.59-4.59L15.17 15 12 18.17z"
  );
}

export function unfoldLessIcon() {
  return pathIcon(
    "M7.41 18.59L8.83 20 12 16.83 15.17 20l1.41-1.41L12 14l-4.59 4.59z" +
      "m9.18-13.18L15.17 4 12 7.17 8.83 4 7.41 5.41 12 10l4.59-4.59z"
  );
}

export function infoIcon() {
  return pathIcon(
    "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2z" +
      "m1 15h-2v-6h2v6zm0-8h-2V7h2v2z"
  );
}

export function starRateIcon() {
  return pathIcon(
    "M12 17.27L18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 " +
      "2 9.24l5.46 4.73L5.82 21z"
  );
}

export function folderIcon() {
  return pathIcon(
    "M10 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V8" +
      "c0-1.1-.9-2-2-2h-8l-2-2z"
  );
}

export function stopIcon() {
  return pathIcon("M6 6h12v12H6z");
}
