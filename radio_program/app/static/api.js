import { formatError } from "./i18n.js";

export class ApiClientError extends Error {
  constructor(code, detail, status) {
    super(formatError(code, detail || ""));
    this.code = code;
    this.detail = detail || "";
    this.status = status;
  }
}

async function request(path, options = {}) {
  const init = {
    headers: { "Content-Type": "application/json" },
    ...options,
  };
  const resp = await fetch(path, init);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new ApiClientError(
      data.code || "http_error",
      data.detail || "",
      resp.status
    );
  }
  return data;
}

export const api = {
  getStatus: () => request("./api/status"),
  getUpcoming: (limit = 30) =>
    request(`./api/stream/upcoming?limit=${limit}`),
  moveUpcoming: (payload) =>
    request("./api/stream/upcoming/move", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeUpcoming: (payload) =>
    request("./api/stream/upcoming/remove", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  reshuffleUpcoming: (payload = {}) =>
    request("./api/stream/upcoming/reshuffle", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  skipUpcomingSlot: (payload) =>
    request("./api/stream/upcoming/skip-slot", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  restoreSkippedSlots: (payload = {}) =>
    request("./api/stream/upcoming/restore-slots", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getQueueCatalog: (q = "", kind = "all", refresh = false, limit = 200) => {
    const p = new URLSearchParams({ q, kind, limit: String(limit) });
    if (refresh) p.set("refresh", "true");
    return request(`./api/stream/upcoming/catalog?${p.toString()}`);
  },
  addManualUpcoming: (payload) =>
    request("./api/stream/upcoming/manual", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeManualUpcoming: (payload) =>
    request("./api/stream/upcoming/manual/remove", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  skipSlot: () => request("./api/stream/skip-slot", { method: "POST" }),
  skipSong: () => request("./api/stream/skip-song", { method: "POST" }),
  setLanguage: (language) =>
    request("./api/settings/language", {
      method: "PUT",
      body: JSON.stringify({ language }),
    }),
  getSettings: () => request("./api/settings"),
  updateSettings: (payload) =>
    request("./api/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  vote: (payload) =>
    request("./api/votes", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listPrograms: () => request("./api/programs"),
  getProgram: (id) => request(`./api/programs/${encodeURIComponent(id)}`),
  createProgram: (payload) =>
    request("./api/programs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateProgram: (id, payload) =>
    request(`./api/programs/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteProgram: (id) =>
    request(`./api/programs/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  activateProgram: (id) =>
    request(`./api/programs/${encodeURIComponent(id)}/activate`, {
      method: "POST",
    }),
  listSources: () => request("./api/sources"),
  createSource: (payload) =>
    request("./api/sources", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateSource: (id, payload) =>
    request(`./api/sources/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteSource: (id) =>
    request(`./api/sources/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  testSource: (payload) =>
    request("./api/sources/test", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rescanSource: (id) =>
    request(`./api/sources/${encodeURIComponent(id)}/rescan`, {
      method: "POST",
    }),
  listSourceEpisodes: (id, fresh = false) =>
    request(
      `./api/sources/${encodeURIComponent(id)}/episodes` +
        (fresh ? "?bypass_cache=true" : "")
    ),
  listSourceFiles: (id, fresh = false) =>
    request(
      `./api/sources/${encodeURIComponent(id)}/files` +
        (fresh ? "?bypass_cache=true" : "")
    ),
  listContents: (pid = null) =>
    request(
      pid
        ? `./api/contents?parent_source_id=${encodeURIComponent(pid)}`
        : "./api/contents"
    ),
  createContent: (payload) =>
    request("./api/contents", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateContent: (id, payload) =>
    request(`./api/contents/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteContent: (id) =>
    request(`./api/contents/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  exportConfigUrl: (programId = null) =>
    programId
      ? `./api/config/export?program_id=${encodeURIComponent(programId)}`
      : "./api/config/export",
  exportSourcesUrl: () => "./api/config/export?scope=sources",
  importConfig: (jsonText) =>
    request("./api/config/import", {
      method: "POST",
      body: jsonText,
    }),
  listMediaFolders: () => request("./api/media-folders"),
  listCastDevices: (prewarm = false) =>
    request(
      prewarm ? "./api/cast/devices?prewarm=true" : "./api/cast/devices"
    ),
  discoverCast: () => request("./api/cast/discover", { method: "POST" }),
  castPlay: (device_id) =>
    request("./api/cast/play", {
      method: "POST",
      body: JSON.stringify({ device_id }),
    }),
  castStop: (device_id) =>
    request("./api/cast/stop", {
      method: "POST",
      body: JSON.stringify({ device_id }),
    }),
  getPodcastCache: () => request("./api/podcast-cache/episodes"),
  updatePodcastCacheSettings: (autoDelete) =>
    request("./api/podcast-cache/settings", {
      method: "PUT",
      body: JSON.stringify({
        auto_delete_played_episodes: Boolean(autoDelete),
      }),
    }),
  clearPodcastCache: (episodes) =>
    request("./api/podcast-cache/clear", {
      method: "POST",
      body: JSON.stringify({ episodes }),
    }),
  precacheContent: (id) =>
    request(`./api/contents/${encodeURIComponent(id)}/precache`, {
      method: "POST",
    }),
};
