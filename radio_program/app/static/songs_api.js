import { ApiClientError } from "./api.js";

async function reqJson(path, options = {}) {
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

export const songsApi = {
  getSongTree: (sourceId = "", refresh = false) => {
    const p = new URLSearchParams();
    if (sourceId) p.set("source_id", sourceId);
    if (refresh) p.set("refresh", "true");
    const qs = p.toString();
    return reqJson(qs ? `./api/songs/tree?${qs}` : "./api/songs/tree");
  },
  getSongDetails: (sourceId, filePath) => {
    const p = new URLSearchParams({
      source_id: sourceId,
      file_path: filePath,
    });
    return reqJson(`./api/songs/details?${p.toString()}`);
  },
  songPreviewUrl: (sourceId, filePath) => {
    const p = new URLSearchParams({
      source_id: sourceId,
      file_path: filePath,
    });
    return `./api/songs/preview?${p.toString()}`;
  },
  rateSong: (payload) =>
    reqJson("./api/songs/rate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rateFolder: (payload) =>
    reqJson("./api/songs/rate-folder", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
