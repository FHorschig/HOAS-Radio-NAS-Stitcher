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
    const isUp = state.modal?.kind === "upcoming";
    if (backdropDown && evt.target === modalRoot && isUp) {
      actions.closeModal();
    }
    backdropDown = false;
  });
  window.addEventListener("keydown", (evt) => {
    if (evt.key !== "Escape") return;
    if (state.castOpen) actions.closeCast();
    else if (state.modal?.kind === "upcoming") actions.closeModal();
  });
}
