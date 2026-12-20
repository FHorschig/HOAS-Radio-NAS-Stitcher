import { formatError } from "./i18n.js";
import { handleAuthExpired, isAuthExpiredResponse } from "./pwa.js";

export class ApiClientError extends Error {
  constructor(code, detail, status) {
    super(formatError(code, detail || ""));
    this.code = code;
    this.detail = detail || "";
    this.status = status;
  }
}

export async function requestJson(path, options = {}) {
  const init = {
    credentials: "same-origin",
    redirect: "manual",
    ...options,
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  };
  const resp = await fetch(path, init);
  if (isAuthExpiredResponse(resp)) {
    handleAuthExpired();
    throw new ApiClientError("auth_expired", "", resp.status || 401);
  }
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
  getStatus: () => requestJson("./api/status"),
  getUpcoming: (limit = 30) =>
    requestJson(`./api/stream/upcoming?limit=${limit}`),
  moveUpcoming: (payload) =>
    requestJson("./api/stream/upcoming/move", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeUpcoming: (payload) =>
    requestJson("./api/stream/upcoming/remove", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  reshuffleUpcoming: (payload = {}) =>
    requestJson("./api/stream/upcoming/reshuffle", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  skipUpcomingSlot: (payload) =>
    requestJson("./api/stream/upcoming/skip-slot", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  restoreSkippedSlots: (payload = {}) =>
    requestJson("./api/stream/upcoming/restore-slots", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getQueueCatalog: (q = "", kind = "all", refresh = false, limit = 200) => {
    const p = new URLSearchParams({ q, kind, limit: String(limit) });
    if (refresh) p.set("refresh", "true");
    return requestJson(`./api/stream/upcoming/catalog?${p.toString()}`);
  },
  addManualUpcoming: (payload) =>
    requestJson("./api/stream/upcoming/manual", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeManualUpcoming: (payload) =>
    requestJson("./api/stream/upcoming/manual/remove", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  skipSlot: () => requestJson("./api/stream/skip-slot", { method: "POST" }),
  skipSong: () => requestJson("./api/stream/skip-song", { method: "POST" }),
  setLanguage: (language) =>
    requestJson("./api/settings/language", {
      method: "PUT",
      body: JSON.stringify({ language }),
    }),
  getSettings: () => requestJson("./api/settings"),
  updateSettings: (payload) =>
    requestJson("./api/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  vote: (payload) =>
    requestJson("./api/votes", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listPrograms: () => requestJson("./api/programs"),
  getProgram: (id) => requestJson(`./api/programs/${encodeURIComponent(id)}`),
  createProgram: (payload) =>
    requestJson("./api/programs", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateProgram: (id, payload) =>
    requestJson(`./api/programs/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteProgram: (id) =>
    requestJson(`./api/programs/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  activateProgram: (id) =>
    requestJson(`./api/programs/${encodeURIComponent(id)}/activate`, {
      method: "POST",
    }),
  listSources: () => requestJson("./api/sources"),
  createSource: (payload) =>
    requestJson("./api/sources", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateSource: (id, payload) =>
    requestJson(`./api/sources/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteSource: (id) =>
    requestJson(`./api/sources/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  testSource: (payload) =>
    requestJson("./api/sources/test", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rescanSource: (id) =>
    requestJson(`./api/sources/${encodeURIComponent(id)}/rescan`, {
      method: "POST",
    }),
  listSourceEpisodes: (id, fresh = false) =>
    requestJson(
      `./api/sources/${encodeURIComponent(id)}/episodes` +
        (fresh ? "?bypass_cache=true" : "")
    ),
  listSourceFiles: (id, fresh = false) =>
    requestJson(
      `./api/sources/${encodeURIComponent(id)}/files` +
        (fresh ? "?bypass_cache=true" : "")
    ),
  listContents: (pid = null) =>
    requestJson(
      pid
        ? `./api/contents?parent_source_id=${encodeURIComponent(pid)}`
        : "./api/contents"
    ),
  createContent: (payload) =>
    requestJson("./api/contents", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateContent: (id, payload) =>
    requestJson(`./api/contents/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteContent: (id) =>
    requestJson(`./api/contents/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  exportConfigUrl: (programId = null) =>
    programId
      ? `./api/config/export?program_id=${encodeURIComponent(programId)}`
      : "./api/config/export",
  exportSourcesUrl: () => "./api/config/export?scope=sources",
  importConfig: (jsonText) =>
    requestJson("./api/config/import", {
      method: "POST",
      body: jsonText,
    }),
  listMediaFolders: () => requestJson("./api/media-folders"),
  listCastDevices: (prewarm = false) =>
    requestJson(
      prewarm ? "./api/cast/devices?prewarm=true" : "./api/cast/devices"
    ),
  discoverCast: () => requestJson("./api/cast/discover", { method: "POST" }),
  castPlay: (device_id) =>
    requestJson("./api/cast/play", {
      method: "POST",
      body: JSON.stringify({ device_id }),
    }),
  castStop: (device_id) =>
    requestJson("./api/cast/stop", {
      method: "POST",
      body: JSON.stringify({ device_id }),
    }),
  getPodcastCache: () => requestJson("./api/podcast-cache/episodes"),
  updatePodcastCacheSettings: (autoDelete) =>
    requestJson("./api/podcast-cache/settings", {
      method: "PUT",
      body: JSON.stringify({
        auto_delete_played_episodes: Boolean(autoDelete),
      }),
    }),
  clearPodcastCache: (episodes) =>
    requestJson("./api/podcast-cache/clear", {
      method: "POST",
      body: JSON.stringify({ episodes }),
    }),
  precacheContent: (id) =>
    requestJson(`./api/contents/${encodeURIComponent(id)}/precache`, {
      method: "POST",
    }),
};
