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
    status: null,
    listening: false,
    castOpen: false,
    castData: null,
    upcomingData: null,
    upcomingBusy: false,
    modal: null,
    songsSourceId: "",
    songsData: null,
    songsLoading: false,
    songsError: "",
    songsUi: {
      query: "",
      filter: "all",
      sort: "name_asc",
      expanded: new Set(),
    },
    songPreview: {
      sourceId: "",
      filePath: "",
      title: "",
      playing: false,
      currentTime: 0,
      duration: 0,
      pausedLive: false,
    },
  };
}

function roundHotness(val) {
  return Math.round((Number(val) || 0) * 100);
}

export function statusChanged(prev, next) {
  return (
    !prev ||
    prev.current_title !== next.current_title ||
    prev.state !== next.state ||
    prev.active_program_id !== next.active_program_id ||
    prev.active_slot_id !== next.active_slot_id ||
    prev.current_vote !== next.current_vote ||
    prev.current_like_count !== next.current_like_count ||
    roundHotness(prev.current_hotness) !== roundHotness(next.current_hotness)
  );
}
