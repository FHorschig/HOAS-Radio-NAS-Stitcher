export function createInitialState() {
  return {
    view: "programs",
    activeProgramId: "",
    programs: [],
    sources: [],
    sourcesFilter: null,
    mediaFolders: [""],
    editorProgram: null,
    editorBaseline: "",
    settings: null,
    settingsDraft: null,
    settingsBaseline: "",
    settingsError: "",
    podcastCache: null,
    currentHash: "",
    timelineDetailed: false,
    status: null,
    listening: false,
    castOpen: false,
    castData: null,
    upcomingData: null,
    upcomingBusy: false,
    modal: null,
  };
}

export function statusChanged(prev, next) {
  return (
    !prev ||
    prev.current_title !== next.current_title ||
    prev.state !== next.state ||
    prev.active_program_id !== next.active_program_id ||
    prev.active_slot_id !== next.active_slot_id ||
    prev.current_vote !== next.current_vote ||
    prev.current_hotness !== next.current_hotness
  );
}
