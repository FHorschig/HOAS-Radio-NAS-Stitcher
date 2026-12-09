import { api } from "./api.js";
import { countChildContents, rootSourcesOnly } from "./content_summary.js";
import { clearEl, el } from "./dom.js";
import { buildSearchableFolderField } from "./folder_picker.js";
import { formatTestPreview, t } from "./i18n.js";
import {
  buildRescanButton, buildSourceFilterBar, defaultSourceFilter,
  filterAndSortSources, makeSelect, sourceTypeLabel,
} from "./source_filter.js";
import { initSourceDraft, sourceDraftSnapshot } from "./unsaved.js";

export function renderSourcesListModal(root, state, actions) {
  clearEl(root);
  const filter = state.modal.filter || defaultSourceFilter();
  state.modal.filter = filter;
  const listEl = el("div", { className: "list-scroll" });
  const renderRows = () => populateSourceList(listEl, state, filter, actions);
  renderRows();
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
      buildSourceFilterBar(filter, renderRows),
      listEl,
      el("div", { className: "row" }, [
        el("button", { text: t("close"), onClick: actions.closeModal }),
      ]),
    ])
  );
}

function populateSourceList(listEl, state, filter, actions) {
  clearEl(listEl);
  const roots = rootSourcesOnly(state.sources);
  const shown = filterAndSortSources(roots, filter);
  if (!shown.length) {
    listEl.appendChild(
      el("div", { className: "muted", text: t("no_matching_sources") })
    );
    return;
  }
  for (const src of shown) {
    const cnt = countChildContents(state.sources, src.id);
    listEl.appendChild(buildSourceListRow(src, cnt, actions));
  }
}

function buildSourceListRow(src, childCount, actions) {
  const detail = src.type === "file" ? src.path || "/" : src.url || "";
  const sub = detail
    ? `${sourceTypeLabel(src.type)} · ${detail}`
    : sourceTypeLabel(src.type);
  const btns = src.type === "file" ? [buildRescanButton(src)] : [];
  btns.push(
    el("button", {
      text: t("add_content_short"),
      onClick: () => actions.openContentForm(null, src.id),
    }),
    el("button", {
      text: t("edit"),
      onClick: () => actions.openSourceForm(src),
    }),
    el("button", {
      className: "btn-danger",
      text: t("delete"),
      onClick: () => actions.deleteSource(src),
    })
  );
  return el("div", { className: "list-item" }, [
    el("div", { className: "list-item-main" }, [
      el("div", { className: "row" }, [
        el("strong", { text: src.name }),
        childCount > 0
          ? el("span", {
              className: "badge badge-content",
              text: t("content_count_badge", { count: childCount }),
            })
          : null,
      ]),
      el("div", { className: "muted list-sub", text: sub }),
    ]),
    el("div", { className: "row" }, btns),
  ]);
}

export function renderSourceFormModal(root, state, actions) {
  const editing = state.modal.source;
  if (!state.modal.draft) {
    state.modal.draft = initSourceDraft(editing);
    state.modal.baseline = sourceDraftSnapshot(state.modal.draft);
  }
  const draft = state.modal.draft;
  const folderFilter = state.modal.folderFilter || defaultSourceFilter();
  state.modal.folderFilter = folderFilter;
  let testState = { busy: false, ok: null, text: "" };

  function rerender() {
    clearEl(root);
    const title = editing ? t("source_edit_title") : t("source_new_title");
    const onSave = () =>
      actions.saveSource(editing?.id || null, toPayload(draft));
    root.appendChild(
      el("div", { className: "modal-box" }, [
        el("h3", { text: title }),
        buildNameField(draft),
        buildTypeField(draft, rerender),
        buildTypeSpecificFields(draft, state.mediaFolders, folderFilter),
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
      ])
    );
  }
  rerender();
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
      onInput: (e) => { draft.name = e.target.value; },
    }),
  ]);
}

function buildTypeField(draft, rerender) {
  const pairs = [
    ["radio", t("type_radio")],
    ["file", t("type_file")],
    ["podcast", t("type_podcast")],
  ];
  const sel = makeSelect(pairs, draft.type, (v) => {
    draft.type = v;
    rerender();
  });
  return el("div", { className: "field" }, [
    el("label", { text: t("source_type") }),
    sel,
  ]);
}

function buildTypeSpecificFields(draft, folders, folderFilter) {
  if (draft.type === "file") {
    return buildSearchableFolderField(draft, folders, folderFilter);
  }
  const urlField = el("div", { className: "field" }, [
    el("label", { text: t("source_url") }),
    el("input", {
      type: "url",
      value: draft.url,
      placeholder: "https://...",
      onInput: (e) => { draft.url = e.target.value; },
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
      makeSelect(orders, draft.podcast_order, (v) => {
        draft.podcast_order = v;
      }),
    ]),
    el("div", { className: "field" }, [
      el("label", { text: t("podcast_filter") }),
      makeSelect(filters, draft.podcast_age_filter, (v) => {
        draft.podcast_age_filter = v;
      }),
    ]),
  ]);
}

function buildTestRow(draft, testState, setTest) {
  const cls = testState.ok === null
    ? "muted"
    : testState.ok ? "badge badge-ok" : "badge badge-err";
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
