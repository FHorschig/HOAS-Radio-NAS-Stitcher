export function createHashNav({
  state,
  applyHashRoute,
  leaveAndClear,
  closeModal,
  isConfirmOpen,
}) {
  let skipHashChange = null;

  async function navigateTo(targetHash) {
    if (targetHash === state.currentHash && state.view === "editor") {
      if (state.modal) await closeModal();
      return;
    }
    if (!(await leaveAndClear())) return;
    if (window.location.hash !== targetHash) {
      skipHashChange = targetHash;
      window.location.hash = targetHash;
    }
    await applyHashRoute(targetHash);
  }

  async function handleHashRoute() {
    const targetHash = window.location.hash || "#programs";
    const skip = skipHashChange;
    skipHashChange = null;
    if (skip && targetHash === skip) return;
    if (isConfirmOpen()) return;
    if (state.currentHash && targetHash !== state.currentHash) {
      if (!(await leaveAndClear())) {
        skipHashChange = state.currentHash;
        window.location.hash = state.currentHash;
        return;
      }
    }
    await applyHashRoute(targetHash);
  }

  return { navigateTo, handleHashRoute };
}
