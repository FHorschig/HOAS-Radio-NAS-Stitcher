import { api } from "./api.js";
import { clearEl, el } from "./dom.js";
import { t } from "./i18n.js";
import { buildSearchableSourceSelect } from "./source_filter.js";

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
            pc: res.programs_created,
            pu: res.programs_updated,
          })
        );
      } catch (err) {
        window.alert(err.message || "Import failed");
      }
    },
  });
  const btn = el("button", {
    text: t("import_json"),
    onClick: () => fileIn.click(),
  });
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
        el("button", {
          text: t("export_json"),
          onClick: () => triggerDownload(api.exportConfigUrl()),
        }),
        importBtn,
        el("button", {
          text: t("manage_sources"),
          onClick: () => actions.openSourcesModal(),
        }),
        el("button", {
          className: "btn-primary",
          text: t("new_program"),
          onClick: () => actions.openNewProgramModal(),
        }),
      ]),
    ])
  );
  const cards = state.programs.map((prog) =>
    renderProgramCard(prog, prog.id === state.activeProgramId, srcMap, actions)
  );
  root.appendChild(el("div", { className: "card-grid" }, cards));
}

function renderProgramCard(prog, isActive, srcMap, actions) {
  const defName = srcMap.get(prog.default_source_id) || prog.default_source_id;
  const fbName = srcMap.get(prog.fallback_source_id) || prog.fallback_source_id;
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
    el("div", {
      className: "muted",
      text: `${t("fallback_source")}: ${fbName}`,
    }),
    el("div", {
      className: "muted",
      text: t("slot_count", { count: prog.slot_count }),
    }),
    el("div", { className: "card-actions" }, [
      el("button", {
        className: isActive ? "" : "btn-primary",
        disabled: isActive,
        text: t("activate"),
        onClick: () => actions.activateProgram(prog.id),
      }),
      el("button", {
        text: t("edit"),
        onClick: () => actions.openProgram(prog.id),
      }),
      el("button", {
        text: t("export_short"),
        onClick: () => triggerDownload(api.exportConfigUrl(prog.id)),
      }),
      el("button", {
        className: "btn-danger",
        text: t("delete"),
        onClick: () => actions.deleteProgram(prog),
      }),
    ]),
  ]);
}

export function renderNewProgramModal(root, state, actions) {
  clearEl(root);
  const form = {
    name: "",
    default_source_id: state.sources[0]?.id || "",
    fallback_source_id: state.sources[1]?.id || state.sources[0]?.id || "",
    crossfade_ms: 500,
  };
  const nameIn = el("input", {
    type: "text",
    value: form.name,
    onInput: (e) => {
      form.name = e.target.value;
    },
  });
  const defSel = buildSearchableSourceSelect(
    state.sources,
    form.default_source_id,
    (v) => {
      form.default_source_id = v;
    }
  );
  const fbSel = buildSearchableSourceSelect(
    state.sources,
    form.fallback_source_id,
    (v) => {
      form.fallback_source_id = v;
    }
  );
  const box = el("div", { className: "modal-box" }, [
    el("h3", { text: t("create_program_heading") }),
    el("div", { className: "field" }, [
      el("label", { text: t("program_name") }),
      nameIn,
    ]),
    el("div", { className: "field" }, [
      el("label", { text: t("default_source") }),
      defSel,
    ]),
    el("div", { className: "field" }, [
      el("label", { text: t("fallback_source") }),
      fbSel,
    ]),
    el("div", { className: "row" }, [
      el("button", {
        className: "btn-primary",
        text: t("save"),
        onClick: () => actions.createProgram(form),
      }),
      el("button", { text: t("cancel"), onClick: actions.closeModal }),
    ]),
  ]);
  root.appendChild(box);
}
