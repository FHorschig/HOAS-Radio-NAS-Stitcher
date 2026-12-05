import { api } from "./api.js";
import { clearEl, el } from "./dom.js";
import { formatTestPreview, t } from "./i18n.js";

export function renderSourcesListModal(root, state, actions) {
  clearEl(root);
  const rows = state.sources.map((src) =>
    el("div", { className: "list-item" }, [
      el("div", {}, [
        el("strong", { text: src.name }),
        el("div", { className: "muted", text: typeLabel(src.type) }),
      ]),
      el("div", { className: "row" }, [
        el("button", {
          text: t("edit"),
          onClick: () => actions.openSourceForm(src),
        }),
        el("button", {
          className: "btn-danger",
          text: t("delete"),
          onClick: () => actions.deleteSource(src),
        }),
      ]),
    ])
  );
  root.appendChild(
    el("div", { className: "modal-box" }, [
      el("div", { className: "toolbar" }, [
        el("h3", { text: t("sources_title") }),
        el("button", {
          className: "btn-primary",
          text: t("add_source"),
          onClick: () => actions.openSourceForm(null),
        }),
      ]),
      ...rows,
      el("div", { className: "row" }, [
        el("button", { text: t("close"), onClick: actions.closeModal }),
      ]),
    ])
  );
}

export function renderSourceFormModal(root, state, actions) {
  const editing = state.modal.source;
  const draft = state.modal.draft || initSourceDraft(editing);
  state.modal.draft = draft;
  let testState = { busy: false, ok: null, text: "" };

  function rerender() {
    clearEl(root);
    const title = editing ? t("source_edit_title") : t("source_new_title");
    const onSave = () =>
      actions.saveSource(editing?.id || null, toPayload(draft));
    const box = el("div", { className: "modal-box" }, [
      el("h3", { text: title }),
      buildNameField(draft),
      buildTypeField(draft, rerender),
      buildTypeSpecificFields(draft, state.mediaFolders),
      buildTestRow(draft, testState, (next) => {
        testState = next;
        rerender();
      }),
      el("div", { className: "row" }, [
        el("button", {
          className: "btn-primary",
          text: t("save"),
          onClick: onSave,
        }),
        el("button", { text: t("cancel"), onClick: actions.closeModal }),
      ]),
    ]);
    root.appendChild(box);
  }
  rerender();
}

function initSourceDraft(src) {
  return {
    name: src?.name || "",
    type: src?.type || "radio",
    url: src?.url || "",
    path: src?.path ?? "",
    podcast_order: src?.podcast_order || "newest_first",
    podcast_age_filter: src?.podcast_age_filter || "all",
  };
}

function toPayload(draft) {
  return {
    name: draft.name.trim(),
    type: draft.type,
    url: draft.type === "file" ? null : draft.url.trim(),
    path: draft.type === "file" ? draft.path : null,
    podcast_order: draft.podcast_order,
    podcast_age_filter: draft.podcast_age_filter,
  };
}

function buildNameField(draft) {
  return el("div", { className: "field" }, [
    el("label", { text: t("source_name") }),
    el("input", {
      type: "text",
      value: draft.name,
      onInput: (e) => {
        draft.name = e.target.value;
      },
    }),
  ]);
}

function buildTypeField(draft, rerender) {
  const pairs = [
    ["radio", t("type_radio")],
    ["file", t("type_file")],
    ["podcast", t("type_podcast")],
  ];
  const sel = buildSelect(pairs, draft.type, (v) => {
    draft.type = v;
    rerender();
  });
  return el("div", { className: "field" }, [
    el("label", { text: t("source_type") }),
    sel,
  ]);
}

function buildTypeSpecificFields(draft, folders) {
  if (draft.type === "file") {
    return buildFolderSelect(draft, folders);
  }
  const urlField = el("div", { className: "field" }, [
    el("label", { text: t("source_url") }),
    el("input", {
      type: "url",
      value: draft.url,
      placeholder: "https://...",
      onInput: (e) => {
        draft.url = e.target.value;
      },
    }),
  ]);
  if (draft.type === "radio") {
    return urlField;
  }
  return el("div", { className: "field" }, [
    urlField,
    buildPodcastOptions(draft),
  ]);
}

function buildFolderSelect(draft, folders) {
  const list = folders && folders.length ? folders : [""];
  const pairs = list.map((f) => [f, f === "" ? t("folder_root") : f]);
  const chosen = list.includes(draft.path) ? draft.path : "";
  const sel = buildSelect(pairs, chosen, (v) => {
    draft.path = v;
  });
  return el("div", { className: "field" }, [
    el("label", { text: t("source_folder") }),
    sel,
  ]);
}

function buildPodcastOptions(draft) {
  const orders = [
    ["oldest_first", t("order_oldest")],
    ["newest_first", t("order_newest")],
  ];
  const filters = [
    ["today", t("filter_today")],
    ["this_week", t("filter_week")],
    ["this_month", t("filter_month")],
    ["this_year", t("filter_year")],
    ["all", t("filter_all")],
  ];
  return el("div", { className: "form-grid" }, [
    el("div", { className: "field" }, [
      el("label", { text: t("podcast_order") }),
      buildSelect(orders, draft.podcast_order, (v) => {
        draft.podcast_order = v;
      }),
    ]),
    el("div", { className: "field" }, [
      el("label", { text: t("podcast_filter") }),
      buildSelect(filters, draft.podcast_age_filter, (v) => {
        draft.podcast_age_filter = v;
      }),
    ]),
  ]);
}

function buildSelect(pairs, selected, onChange) {
  const sel = el(
    "select",
    { onChange: (e) => onChange(e.target.value) },
    pairs.map(([val, label]) => el("option", { value: val, text: label }))
  );
  sel.value = selected;
  return sel;
}

function buildTestRow(draft, testState, setTest) {
  const cls =
    testState.ok === null
      ? "muted"
      : testState.ok
        ? "badge badge-ok"
        : "badge badge-err";
  const badge = testState.text
    ? el("div", { className: cls, text: testState.text })
    : null;
  return el("div", { className: "field" }, [
    el("div", { className: "row" }, [
      el("button", {
        disabled: testState.busy,
        text: testState.busy ? t("testing") : t("test_source"),
        onClick: () => runSourceTest(draft, setTest),
      }),
    ]),
    badge,
  ]);
}

async function runSourceTest(draft, setTest) {
  setTest({ busy: true, ok: null, text: "" });
  try {
    const res = await api.testSource(toPayload(draft));
    setTest({ busy: false, ok: res.ok, text: formatTestPreview(res) });
  } catch (err) {
    setTest({ busy: false, ok: false, text: err.message });
  }
}

function typeLabel(type) {
  if (type === "file") {
    return t("type_file");
  }
  if (type === "podcast") {
    return t("type_podcast");
  }
  return t("type_radio");
}
