const INGRESS_MARKER = "/api/hassio_ingress/";

let authExpiredHandler = null;
let reloadScheduled = false;
let dirtyNoticeShown = false;

export function setAuthExpiredHandler(fn) {
  authExpiredHandler = typeof fn === "function" ? fn : null;
}

export function clearAuthNotice() {
  dirtyNoticeShown = false;
}

export function resetAuthStateForTests() {
  authExpiredHandler = null;
  reloadScheduled = false;
  dirtyNoticeShown = false;
}

export function isIngressPath(pathname) {
  return String(pathname || "").includes(INGRESS_MARKER);
}

export function isAuthExpiredResponse(resp) {
  if (!resp) return false;
  if (resp.type === "opaqueredirect" || resp.status === 401) {
    return true;
  }
  const ct = String(resp.headers?.get?.("content-type") || "").toLowerCase();
  return Boolean(resp.ok && ct.includes("text/html"));
}

export function createAuthExpiredHandler(opts = {}) {
  const isDirty = opts.isDirty || (() => false);
  const onDirty = opts.onDirty || (() => {});
  const reload = opts.reload || (() => window.location.reload());
  return () => {
    if (isDirty()) {
      if (!dirtyNoticeShown) {
        dirtyNoticeShown = true;
        onDirty();
      }
      return;
    }
    if (reloadScheduled) return;
    reloadScheduled = true;
    reload();
  };
}

export function handleAuthExpired() {
  if (authExpiredHandler) {
    authExpiredHandler();
    return;
  }
  if (reloadScheduled) return;
  reloadScheduled = true;
  if (typeof window !== "undefined" && window.location?.reload) {
    window.location.reload();
  }
}

export function registerPwaServiceWorker() {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) {
    return;
  }
  if (typeof window === "undefined") return;
  if (isIngressPath(window.location?.pathname)) return;
  navigator.serviceWorker.register("./sw.js", { scope: "./" }).catch(() => {
    // Ignore registration errors on non-secure or restricted origins.
  });
}
