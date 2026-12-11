function isInside(evt, root) {
  const path = evt.composedPath ? evt.composedPath() : [];
  return (
    path.includes(root) || Boolean(evt.target && root.contains?.(evt.target))
  );
}

export function bindDismissals({ state, actions, popoverRoot, modalRoot }) {
  let backdropDown = false;
  document.addEventListener("pointerdown", (evt) => {
    if (!state.castOpen || isInside(evt, popoverRoot)) return;
    if (evt.target?.closest?.("[data-cast-toggle]")) return;
    actions.closeCast();
  });
  modalRoot.addEventListener("pointerdown", (evt) => {
    backdropDown = evt.target === modalRoot;
  });
  modalRoot.addEventListener("click", (evt) => {
    const kind = state.modal?.kind;
    if (backdropDown && evt.target === modalRoot) {
      if (kind === "upcoming") actions.closeModal();
      else if (kind === "queue_now") actions.closeQueueNow();
    }
    backdropDown = false;
  });
  window.addEventListener("keydown", (evt) => {
    if (evt.key !== "Escape") return;
    if (state.castOpen) actions.closeCast();
    else if (state.modal?.kind === "upcoming") actions.closeModal();
    else if (state.modal?.kind === "queue_now") actions.closeQueueNow();
  });
}
