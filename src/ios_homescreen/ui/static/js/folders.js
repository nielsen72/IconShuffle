// The "Suggest folders" dialog: the loose apps grouped by category. Nothing changes in
// the draft until the button is pressed, and nothing on the phone until Apply.

import { useState } from "preact/hooks";
import * as actions from "./actions.js";
import { Modal } from "./dialogs.js";
import { html } from "./html.js";
import { t } from "./i18n.js";
import { getState, setState } from "./store.js";
import { Icon } from "./visuals.js";

// Same keys and order as categories.CATEGORIES on the server.
export const CATEGORIES = ["social", "work", "official", "finance", "shopping", "food", "travel", "health", "home", "photo", "entertainment", "news", "education", "games", "utilities"];

export function categoryNames() {
  return Object.fromEntries(CATEGORIES.map((key) => [key, t(`category.${key}`)]));
}

// An app with a native select on top: a click opens the list of folders to put it in.
function Chip({ app, category, names, onMove }) {
  return html`<label class="suggest-chip">
    <span class="chip-icon"><${Icon} id=${app.id} name=${app.name} /></span>
    <span class="chip-name">${app.name}</span>
    <select
      aria-label=${t("folders.choose", { name: app.name })}
      title=${t("folders.choose", { name: app.name })}
      value=${category || ""}
      onChange=${(e) => onMove(app.id, e.currentTarget.value)}
    >
      <option value="">${t("folders.leave")}</option>
      ${CATEGORIES.map((key) => html`<option value=${key}>${names[key]}</option>`)}
    </select>
  </label>`;
}

export function FoldersDialog() {
  const { apps, keepFirst } = getState().dialog;
  const [moved, setMoved] = useState({});
  const [renamed, setRenamed] = useState({});
  const [off, setOff] = useState({});
  const defaults = categoryNames();
  const names = Object.fromEntries(CATEGORIES.map((key) => [key, renamed[key]?.trim() || defaults[key]]));
  const place = (app) => moved[app.id] ?? app.category ?? "";
  const onMove = (id, category) => setMoved({ ...moved, [id]: category });
  const groups = CATEGORIES.map((key) => ({ key, apps: (apps || []).filter((app) => place(app) === key) })).filter((group) => group.apps.length);
  const rest = (apps || []).filter((app) => !place(app));
  const chosen = groups.filter((group) => !off[group.key]);
  const chips = (list) =>
    html`<div class="suggest-chips">
      ${list.map((app) => html`<${Chip} key=${app.id} app=${app} category=${place(app)} names=${names} onMove=${onMove} />`)}
    </div>`;
  return html`<${Modal} title=${t("folders.title")} wide onClose=${() => setState({ dialog: null })}>
    <h3 class="modal-title">${t("folders.title")}</h3>
    <p class="modal-text">${t("folders.text")}</p>
    <label class="suggest-option">
      <input type="checkbox" checked=${keepFirst} onChange=${(e) => actions.openFolders({ keepFirst: e.currentTarget.checked })} />
      <span>${t("folders.keep_first")}</span>
    </label>
    ${apps === null ? html`<div class="empty"><span class="spinner small"></span> ${t("backups.loading")}</div>` : null}
    ${apps && !groups.length ? html`<div class="empty">${t("folders.none")}</div>` : null}
    ${groups.map(
      (group) => html`<section class=${`suggest-group${off[group.key] ? " is-off" : ""}`} key=${group.key}>
        <div class="suggest-head">
          <input
            type="checkbox"
            checked=${!off[group.key]}
            aria-label=${t("folders.use", { name: names[group.key] })}
            onChange=${(e) => setOff({ ...off, [group.key]: !e.currentTarget.checked })}
          />
          <input
            type="text"
            class="suggest-title"
            maxlength="60"
            aria-label=${t("phone.folder_name")}
            value=${renamed[group.key] ?? defaults[group.key]}
            onInput=${(e) => setRenamed({ ...renamed, [group.key]: e.currentTarget.value })}
          />
          <span class="suggest-count">${group.apps.length}</span>
        </div>
        ${chips(group.apps)}
      </section>`,
    )}
    ${rest.length
      ? html`<section class="suggest-group is-rest" key="rest">
          <div class="suggest-head"><strong>${t("folders.rest")}</strong><span class="suggest-count">${rest.length}</span></div>
          ${chips(rest)}
        </section>`
      : null}
    <div class="modal-actions suggest-actions">
      <button class="btn" onClick=${() => setState({ dialog: null })}>${t("action.cancel")}</button>
      <button
        class="btn btn-primary"
        data-autofocus
        disabled=${!chosen.length}
        onClick=${() => actions.makeFolders(chosen.map((group) => ({ name: names[group.key], apps: group.apps.map((app) => app.id) })))}
      >
        ${t("folders.make", { count: chosen.length })}
      </button>
    </div>
  <//>`;
}
