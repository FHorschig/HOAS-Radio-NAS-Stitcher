import { requestJson } from "./api.js";

export const songsApi = {
  getSongTree: (sourceId = "", refresh = false) => {
    const p = new URLSearchParams();
    if (sourceId) p.set("source_id", sourceId);
    if (refresh) p.set("refresh", "true");
    const qs = p.toString();
    return requestJson(qs ? `./api/songs/tree?${qs}` : "./api/songs/tree");
  },
  getSongDetails: (sourceId, filePath) => {
    const p = new URLSearchParams({
      source_id: sourceId,
      file_path: filePath,
    });
    return requestJson(`./api/songs/details?${p.toString()}`);
  },
  songPreviewUrl: (sourceId, filePath) => {
    const p = new URLSearchParams({
      source_id: sourceId,
      file_path: filePath,
    });
    return `./api/songs/preview?${p.toString()}`;
  },
  rateSong: (payload) =>
    requestJson("./api/songs/rate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rateFolder: (payload) =>
    requestJson("./api/songs/rate-folder", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
