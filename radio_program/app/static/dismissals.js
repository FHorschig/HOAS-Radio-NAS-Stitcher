function isInside(evt, root) {
  const path = evt.composedPath ? evt.composedPath() : [];
  return (
    path.includes(root) || Boolean(evt.target && root.contains?.(evt.target))
  );
}

function isSongModal(kind) {
  return (
    kind === "song_details" || kind === "song_rate" || kind === "folder_rate"
  );
}

function dismissActiveModal(state, actions) {
  if (state.modal?.kind === "upcoming") actions.closeModal();
  else if (state.modal?.kind === "queue_now") actions.closeQueueNow();
  else if (isSongModal(state.modal?.kind)) actions.closeSongModal();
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
    if (backdropDown && evt.target === modalRoot) {
      dismissActiveModal(state, actions);
    }
    backdropDown = false;
  });
  window.addEventListener("keydown", (evt) => {
    if (evt.key !== "Escape") return;
    if (state.castOpen) actions.closeCast();
    else dismissActiveModal(state, actions);
  });
}
