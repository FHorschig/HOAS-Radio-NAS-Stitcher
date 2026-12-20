import { normPath } from "./music_tree_model.js";

export function isSongUnrated(song) {
  return (song.vote || 0) === 0 && (song.like_count || 0) === 0;
}

export function songRatingLevel(song) {
  if ((song.vote || 0) < 0) return -1;
  if (isSongUnrated(song)) return 0;
  const hot = Math.round(Number(song.hotness) || 0);
  const likes = Number(song.like_count) || 0;
  return Math.max(1, Math.min(4, hot > 0 ? hot : likes));
}

function emptyStats() {
  return { total: 0, unrated: 0, liked: 0, disliked: 0 };
}

function addSongStat(stats, song) {
  stats.total += 1;
  if (song.vote < 0) stats.disliked += 1;
  else if (isSongUnrated(song)) stats.unrated += 1;
  else stats.liked += 1;
}

function computeStatsBottomUp(node) {
  const st = emptyStats();
  for (const child of node.dirs.values()) {
    const cs = computeStatsBottomUp(child);
    st.total += cs.total;
    st.unrated += cs.unrated;
    st.liked += cs.liked;
    st.disliked += cs.disliked;
  }
  for (const s of node.files) addSongStat(st, s);
  node.stats = st;
  return st;
}

export function buildSongDirTree(songs) {
  const root = {
    name: "",
    path: "",
    dirs: new Map(),
    files: [],
    stats: emptyStats(),
  };
  for (const song of songs || []) {
    const f = normPath(song.file_path);
    if (!f) continue;
    const parts = f.split("/");
    let cur = root;
    let acc = "";
    for (let i = 0; i < parts.length - 1; i += 1) {
      const seg = parts[i];
      acc = acc ? `${acc}/${seg}` : seg;
      if (!cur.dirs.has(seg)) {
        cur.dirs.set(seg, {
          name: seg,
          path: acc,
          dirs: new Map(),
          files: [],
          stats: emptyStats(),
        });
      }
      cur = cur.dirs.get(seg);
    }
    cur.files.push({ ...song, file_path: f, name: parts[parts.length - 1] });
  }
  computeStatsBottomUp(root);
  return root;
}

export function matchesRatingFilter(song, filterKey) {
  if (filterKey === "unrated") return isSongUnrated(song);
  if (filterKey === "liked") return song.vote > 0 || song.like_count > 0;
  if (filterKey === "disliked") return song.vote < 0;
  return true;
}

export function filterSongTree(node, query, ratingFilter = "all") {
  const q = (query || "").trim().toLowerCase();
  const fKey = ratingFilter || "all";
  const dirMatch = Boolean(q && node.path.toLowerCase().includes(q));
  const childQ = dirMatch ? "" : q;
  const dirs = new Map();
  for (const [k, child] of node.dirs.entries()) {
    const sub = filterSongTree(child, childQ, fKey);
    if (sub) dirs.set(k, sub);
  }
  const files = node.files.filter((s) => {
    if (!matchesRatingFilter(s, fKey)) return false;
    if (!childQ) return true;
    return (
      s.file_path.toLowerCase().includes(childQ) ||
      (s.title || "").toLowerCase().includes(childQ)
    );
  });
  if (node.path !== "" && !dirs.size && !files.length) return null;
  const out = {
    name: node.name,
    path: node.path,
    dirs,
    files,
    stats: node.stats,
  };
  return out;
}

const itemLabel = (x) => x.name ?? x.title ?? x.file_path ?? "";
const byName = (a, b) =>
  itemLabel(a).localeCompare(itemLabel(b), undefined, {
    sensitivity: "base",
  });

export function sortSongDirs(dirs, sortKey) {
  return [...dirs].sort((a, b) => {
    if (sortKey === "name_desc") return byName(b, a);
    if (sortKey === "unrated_first") {
      return (b.stats.unrated - a.stats.unrated) || byName(a, b);
    }
    return byName(a, b);
  });
}

export function sortSongFiles(files, sortKey) {
  return [...files].sort((a, b) => {
    if (sortKey === "name_desc") return byName(b, a);
    if (sortKey === "rating_desc") {
      return (songRatingLevel(b) - songRatingLevel(a)) || byName(a, b);
    }
    if (sortKey === "unrated_first") {
      const ua = isSongUnrated(a) ? 0 : 1;
      const ub = isSongUnrated(b) ? 0 : 1;
      return (ua - ub) || byName(a, b);
    }
    if (sortKey === "plays_desc") {
      return ((b.play_count || 0) - (a.play_count || 0)) || byName(a, b);
    }
    return byName(a, b);
  });
}

export function setAllSongDirsExpanded(node, expandedSet, open) {
  for (const child of node.dirs.values()) {
    if (open) expandedSet.add(child.path);
    else expandedSet.delete(child.path);
    setAllSongDirsExpanded(child, expandedSet, open);
  }
}

export function hasAnyExpandedSongDir(node, expandedSet) {
  for (const child of node.dirs.values()) {
    if (
      expandedSet.has(child.path) ||
      hasAnyExpandedSongDir(child, expandedSet)
    ) {
      return true;
    }
  }
  return false;
}

export function formatSongDuration(sec) {
  if (!sec || sec <= 0) return "";
  const total = Math.floor(sec);
  const mins = Math.floor(total / 60);
  const rem = String(total % 60).padStart(2, "0");
  return `${mins}:${rem}`;
}

export function formatFileSize(bytes) {
  if (!bytes || bytes <= 0) return "–";
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
