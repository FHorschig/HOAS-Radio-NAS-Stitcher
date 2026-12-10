export function normPath(raw) {
  return String(raw || "")
    .trim()
    .replace(/\\/g, "/")
    .replace(/^\/+|\/+$/g, "");
}

export function isFileSelected(filePath, cfg) {
  const f = normPath(filePath);
  if (!f) {
    return false;
  }
  const excl = new Set((cfg.excluded_files || []).map(normPath));
  if (excl.has(f)) {
    return false;
  }
  const files = new Set((cfg.selected_files || []).map(normPath));
  if (files.has(f)) {
    return true;
  }
  return (cfg.selected_dirs || []).some((rawD) => {
    const d = normPath(rawD);
    return d === "" || f.startsWith(`${d}/`);
  });
}

export function countSelectedFiles(allFiles, cfg) {
  let n = 0;
  for (const f of allFiles) {
    if (isFileSelected(f, cfg)) {
      n += 1;
    }
  }
  return n;
}

export function buildDirTree(files) {
  const root = { name: "", path: "", dirs: new Map(), files: [] };
  for (const raw of files) {
    const f = normPath(raw);
    if (!f) {
      continue;
    }
    const parts = f.split("/");
    let cur = root;
    let acc = "";
    for (let i = 0; i < parts.length - 1; i += 1) {
      const seg = parts[i];
      acc = acc ? `${acc}/${seg}` : seg;
      if (!cur.dirs.has(seg)) {
        cur.dirs.set(seg, { name: seg, path: acc, dirs: new Map(), files: [] });
      }
      cur = cur.dirs.get(seg);
    }
    cur.files.push({ name: parts[parts.length - 1], path: f });
  }
  return root;
}

function collectNodeFiles(node) {
  const out = node.files.map((f) => f.path);
  for (const child of node.dirs.values()) {
    out.push(...collectNodeFiles(child));
  }
  return out;
}

export function dirSelectionState(node, cfg) {
  const list = collectNodeFiles(node);
  if (!list.length) {
    return { checked: false, partial: false, sel: 0, total: 0 };
  }
  let sel = 0;
  for (const p of list) {
    if (isFileSelected(p, cfg)) {
      sel += 1;
    }
  }
  return {
    checked: sel === list.length,
    partial: sel > 0 && sel < list.length,
    sel,
    total: list.length,
  };
}

export function toggleDir(dirPath, select, cfg) {
  const d = normPath(dirPath);
  const pref = d ? `${d}/` : "";
  const inDir = (p) => (d === "" ? true : p === d || p.startsWith(pref));
  const keep = (arr) => (arr || []).filter((x) => !inDir(normPath(x)));
  cfg.selected_dirs = keep(cfg.selected_dirs);
  cfg.selected_files = keep(cfg.selected_files);
  cfg.excluded_files = keep(cfg.excluded_files);
  if (select) {
    cfg.selected_dirs.push(d);
  }
}

export function toggleFile(filePath, select, cfg) {
  const f = normPath(filePath);
  const covered = (cfg.selected_dirs || []).some((rawD) => {
    const d = normPath(rawD);
    return d === "" || f.startsWith(`${d}/`);
  });
  const drop = (arr) => (arr || []).filter((x) => normPath(x) !== f);
  cfg.selected_files = drop(cfg.selected_files);
  cfg.excluded_files = drop(cfg.excluded_files);
  if (covered) {
    if (!select) {
      cfg.excluded_files.push(f);
    }
  } else if (select) {
    cfg.selected_files.push(f);
  }
}

export function sortTreeItems(arr, sortKey, isSelectedFn) {
  const cmp = (a, b) =>
    a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
  return [...arr].sort((a, b) => {
    if (sortKey === "name_desc") {
      return cmp(b, a);
    }
    if (sortKey === "selected") {
      const sa = isSelectedFn(a) ? 0 : 1;
      const sb = isSelectedFn(b) ? 0 : 1;
      return sa - sb || cmp(a, b);
    }
    return cmp(a, b);
  });
}

export function filterTreeNode(node, query) {
  if (!query || node.path.toLowerCase().includes(query)) {
    return node;
  }
  const dirs = new Map();
  for (const [k, child] of node.dirs.entries()) {
    const sub = filterTreeNode(child, query);
    if (sub) {
      dirs.set(k, sub);
    }
  }
  const files = node.files.filter((f) => f.path.toLowerCase().includes(query));
  if (!dirs.size && !files.length) {
    return null;
  }
  return { name: node.name, path: node.path, dirs, files };
}

export function setAllExpanded(node, expandedSet, open) {
  for (const child of node.dirs.values()) {
    if (open) {
      expandedSet.add(child.path);
    }
    setAllExpanded(child, expandedSet, open);
  }
}

export function hasAnyExpandedDir(node, expandedSet) {
  for (const child of node.dirs.values()) {
    if (
      expandedSet.has(child.path) ||
      hasAnyExpandedDir(child, expandedSet)
    ) {
      return true;
    }
  }
  return false;
}
