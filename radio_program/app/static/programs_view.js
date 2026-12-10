import { api } from "./api.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { exportIcon, importIcon, pauseIcon, playIcon } from "./icons.js";
import {
  addIcon,
  checkCircleIcon,
  deleteIcon,
  editIcon,
} from "./icons_actions.js";
import { buildSourceOrderList } from "./source_order_list.js";
import { newProgramSnapshot } from "./unsaved.js";

function triggerDownload(url) {
  const link = el("a", { href: url, download: "radio-program-config.json" });
  document.body.appendChild(link);
  link.click();
  link.remove();
}

function buildImportButton(actions) {
  const fileIn = el("input", {
    type: "file",
    accept: ".json,application/json",
    style: "display:none",
    onChange: async (e) => {
      const file = e.target.files?.[0];
      e.target.value = "";
      if (!file) {
        return;
      }
      try {
        const res = await api.importConfig(await file.text());
        await actions.goPrograms();
        window.alert(
          t("import_summary", {
            sc: res.sources_created,
            sd: res.sources_deduplicated,
            sl: res.sources_skipped_local,
            cc: res.contents_created || 0,
            cd: res.contents_deduplicated || 0,
            pc: res.programs_created,
            pu: res.programs_updated,
          })
        );
      } catch (err) {
        window.alert(err.message || "Import failed");
      }
    },
  });
  const btn = el(
    "button",
    {
      className: "header-icon-btn",
      title: t("import_json"),
      "aria-label": t("import_json"),
      onClick: () => fileIn.click(),
    },
    [importIcon()]
  );
  return [fileIn, btn];
}

export function renderProgramsView(root, state, actions) {
  clearEl(root);
  const srcMap = new Map(state.sources.map((s) => [s.id, s.name]));
  const [fileIn, importBtn] = buildImportButton(actions);
  root.appendChild(
    el("div", { className: "toolbar" }, [
      el("h2", { text: t("programs_heading") }),
      el("div", { className: "row" }, [
        fileIn,
        importBtn,
        el(
          "button",
          {
            className: "header-icon-btn btn-primary",
            title: t("new_program"),
            "aria-label": t("new_program"),
            onClick: () => actions.openNewProgramModal(),
          },
          [addIcon()]
        ),
      ]),
    ])
  );
  const cards = state.programs.map((prog) =>
    renderProgramCard(
      prog,
      prog.id === state.activeProgramId,
      Boolean(state.listening),
      srcMap,
      actions
    )
  );
  root.appendChild(el("div", { className: "card-grid" }, cards));
}

function resolveCardChain(prog) {
  if (prog.source_ids?.length) {
    return prog.source_ids;
  }
  const out = [prog.default_source_id];
  if (prog.fallback_source_id && prog.fallback_source_id !== out[0]) {
    out.push(prog.fallback_source_id);
  }
  return out.filter(Boolean);
}

function cardIconBtn(svg, label, onClick, cls = "header-icon-btn") {
  return el(
    "button",
    { className: cls, title: label, "aria-label": label, onClick },
    [svg]
  );
}

function buildActiveActionBtn(isActive, listening, progId, actions) {
  if (!isActive) {
    return cardIconBtn(
      checkCircleIcon(),
      t("activate"),
      () => actions.activateProgram(progId),
      "header-icon-btn btn-primary"
    );
  }
  const label = listening ? t("pause_listen") : t("listen");
  return el(
    "button",
    {
      className: listening
        ? "header-icon-btn btn-primary btn-active"
        : "header-icon-btn btn-primary",
      title: label,
      "aria-label": label,
      "aria-pressed": String(listening),
      onClick: actions.toggleListen,
    },
    [listening ? pauseIcon() : playIcon()]
  );
}

function renderProgramCard(prog, isActive, listening, srcMap, actions) {
  const chain = resolveCardChain(prog);
  const defName = srcMap.get(chain[0]) || chain[0] || "";
  const fbChain = chain
    .slice(1)
    .map((id) => srcMap.get(id) || id)
    .join(" → ");
  return el("article", { className: isActive ? "card active-card" : "card" }, [
    el("div", { className: "toolbar" }, [
      el("strong", { text: prog.name }),
      isActive
        ? el("span", { className: "badge badge-ok", text: t("active_badge") })
        : null,
    ]),
    el("div", {
      className: "muted",
      text: `${t("default_source")}: ${defName}`,
    }),
    fbChain
      ? el("div", {
          className: "muted",
          text: `${t("fallback_source")}: ${fbChain}`,
        })
      : null,
    el("div", {
      className: "muted",
      text: t("slot_count", { count: prog.slot_count }),
    }),
    el("div", { className: "card-actions" }, [
      buildActiveActionBtn(isActive, listening, prog.id, actions),
      cardIconBtn(editIcon(), t("edit"), () => actions.openProgram(prog.id)),
      cardIconBtn(exportIcon(), t("export_short"), () =>
        triggerDownload(api.exportConfigUrl(prog.id))
      ),
      cardIconBtn(
        deleteIcon(),
        t("delete"),
        () => actions.deleteProgram(prog),
        "header-icon-btn btn-danger"
      ),
    ]),
  ]);
}

export function renderNewProgramModal(root, state, actions) {
  clearEl(root);
  if (!state.modal.form) {
    state.modal.form = {
      name: "",
      source_ids: state.sources.slice(0, 2).map((s) => s.id),
      crossfade_ms: 500,
    };
    state.modal.baseline = newProgramSnapshot(state.modal.form);
  }
  const form = state.modal.form;
  const errEl = el("div", { className: "badge badge-err", hidden: true });
  const nameIn = el("input", {
    type: "text",
    value: form.name,
    onInput: (e) => {
      form.name = e.target.value;
    },
  });
  const listWrap = buildSourceOrderList({
    ids: form.source_ids,
    sources: state.sources,
    showRoleBadges: true,
    onChange: () => {
      errEl.hidden = true;
    },
  });
  const box = el("div", { className: "modal-box" }, [
    el("h3", { text: t("create_program_heading") }),
    el("div", { className: "field" }, [
      el("label", { text: t("program_name") }),
      nameIn,
    ]),
    el("div", { className: "field" }, [
      el("label", { text: t("program_sources") }),
      el("div", { className: "muted", text: t("program_sources_hint") }),
      listWrap,
    ]),
    errEl,
    el("div", { className: "row" }, [
      el("button", {
        className: "btn-primary",
        text: t("save"),
        onClick: () => submitNewProgram(form, errEl, actions),
      }),
      el("button", { text: t("cancel"), onClick: actions.closeModal }),
    ]),
  ]);
  root.appendChild(box);
}

function submitNewProgram(form, errEl, actions) {
  if (!form.name.trim()) {
    errEl.textContent = t("err_validation_error");
    errEl.hidden = false;
    return;
  }
  if (!form.source_ids.length) {
    errEl.textContent = t("slot_need_source");
    errEl.hidden = false;
    return;
  }
  actions.createProgram(form);
}
