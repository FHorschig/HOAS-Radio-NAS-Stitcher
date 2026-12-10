export function clearEl(node) {
  while (node.firstChild) {
    node.removeChild(node.firstChild);
  }
}

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  applyAttrs(node, attrs);
  appendChildren(node, children);
  return node;
}

function applyAttrs(node, attrs) {
  for (const [key, val] of Object.entries(attrs || {})) {
    if (val === null || val === undefined || val === false) {
      continue;
    }
    if (key === "className") {
      node.className = val;
    } else if (key === "style") {
      node.setAttribute("style", String(val));
    } else if (key === "text") {
      node.textContent = String(val);
    } else if (key.startsWith("on") && typeof val === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), val);
    } else if (key in node && key !== "list") {
      node[key] = val;
    } else {
      node.setAttribute(key, val === true ? "" : String(val));
    }
  }
}

function appendChildren(node, children) {
  const items = Array.isArray(children) ? children : [children];
  for (const child of items) {
    if (child === null || child === undefined || child === false) {
      continue;
    }
    if (typeof child === "string" || typeof child === "number") {
      node.appendChild(document.createTextNode(String(child)));
    } else {
      node.appendChild(child);
    }
  }
}

export function formatHHMM(totalMinutes) {
  const clamped = Math.max(0, Math.min(1440, Math.round(totalMinutes)));
  const hh = String(Math.floor(clamped / 60)).padStart(2, "0");
  const mm = String(clamped % 60).padStart(2, "0");
  return `${hh}:${mm}`;
}

export function parseHHMM(raw, allow24 = false) {
  const match = /^(\d{1,2}):(\d{2})$/.exec(String(raw || "").trim());
  if (!match) {
    return null;
  }
  const hh = Number(match[1]);
  const mm = Number(match[2]);
  if (allow24 && hh === 24 && mm === 0) {
    return 1440;
  }
  if (hh < 0 || hh > 23 || mm < 0 || mm > 59) {
    return null;
  }
  return hh * 60 + mm;
}
