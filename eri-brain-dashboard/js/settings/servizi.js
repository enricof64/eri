// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → Servizi: connector catalog, server add-ons and the ingest sources (Sorgenti). */
import { api } from '../api.js';
import { escHtml, spinner, toast } from '../ui.js';
import { lang, n, t } from '../i18n.js';
import { integrationChipClass, integrationReason, integrationStateKey, integrationsById } from '../tabs/connectors-model.js';
import { S, cText, fmtAgo, getCatalog, getIntegrations, getMe, getOverview, sect, userColor } from './core.js';
import { renderSharedConnectors } from './connector-forms.js';
import { renderMailProfiles } from './mail-profiles.js';
import { renderMailAdmin } from './mail-admin.js';
import { renderSearchGateway } from './search-gateway.js';

// ── 1b. Servizi — connectors, server add-ons, sources ───────────────────────
// Unified section: the connector catalog (what the brain can link), the server
// add-ons (Kiwix, maps, OCR), and the state of the ingest sources (what the
// pipeline has indexed). It is one administrative question: «how does it talk
// to the outside world?» — connectors, extensions, and data flows.
export async function renderServizi(body) {
  const me = await getMe();
  body.innerHTML = '<div id="svc-cat"></div><div id="svc-addons"></div><div id="svc-search"></div><div id="svc-ingest"></div>';
  await renderConnettori(body.querySelector('#svc-cat'));
  const intData = await getIntegrations(me.user_id);
  const addons = ((intData && intData.items) || []).filter(it => it.kind === 'addon');
  if (addons.length) {
    body.querySelector('#svc-addons').innerHTML = sect(t('tab.sistema.int.addons_title'), `<p class="settings-note">${escHtml(t('tab.sistema.servizi.addons_note'))}</p>` + integrationRowsHtml(addons));
  }
  // ERI Search settings (administrators; nothing when the gateway is not configured)
  if (me.is_admin) await renderSearchGateway(body.querySelector('#svc-search'));
  // the ingest pipelines and what they indexed (its own titled sections)
  await renderSorgenti(body.querySelector('#svc-ingest'));
}

// ── 2. Sorgenti ──────────────────────────────────────────────────────────────
async function renderSorgenti(body) {
  const ov = await getOverview();

  const cards = ov.sources.map(s => {
    const cls = !s.configured ? 'conn--off'
      : (s.last_error || (s.docs === 0 && s.kind !== 'derivato')) ? 'conn--warn' : 'conn--ok';
    const dist = s.distill || {};
    const distStr = Object.keys(dist).length
      ? Object.entries(dist).map(([k, v]) => `${k} ${n(v)}`).join(' · ') : '—';
    return `
      <div class="conn ${escHtml(cls)}">
        <div class="conn-head">
          <span>${escHtml(s.icon)}</span>
          <span class="conn-name">${escHtml(s.label)}</span>
          <span class="conn-kind">${escHtml(s.kind)}</span>
        </div>
        <div class="conn-nums">
          <div class="conn-num"><b>${n(s.docs)}</b><span>${escHtml(t('tab.sistema.kpi.docs'))}</span></div>
          <div class="conn-num"><b>${n(s.chunks)}</b><span>${escHtml(t('tab.sistema.conn.chunks'))}</span></div>
          ${s.tombstones ? `<div class="conn-num"><b>${n(s.tombstones)}</b><span>${escHtml(t('tab.sistema.conn.removed'))}</span></div>` : ''}
        </div>
        ${splitBar(s.by_user)}
        <div class="conn-meta">
          <b>${escHtml(t('tab.sistema.conn.last_run'))}</b> ${escHtml(fmtAgo(s.last_completed_at))}<br>
          <b>${escHtml(t('tab.sistema.conn.routing'))}</b> ${escHtml(s.routing)}<br>
          <b>${escHtml(t('tab.sistema.conn.credentials'))}</b> ${s.creds === 'registry'
            ? escHtml(t('tab.sistema.conn.creds_registry'))
            : s.creds === 'env' ? escHtml(t('tab.sistema.conn.creds_env')) : '—'}<br>
          <b>${escHtml(t('tab.sistema.conn.distillation'))}</b> ${escHtml(distStr)}
        </div>
        ${s.last_error ? `<div class="conn-err">${escHtml(s.last_error)}</div>` : ''}
      </div>`;
  }).join('');

  body.innerHTML = `
    ${sect(t('tab.sistema.pipeline'), ov.sources.map(pipeRow).join('') +
      `<div class="settings-note">${escHtml(t('tab.sistema.pipeline_note'))}</div>`)}

    ${sect(t('tab.sistema.connectors'), `<div class="conn-grid">${cards}</div>
      <div class="settings-note">${escHtml(t('tab.sistema.conn.legend'))}</div>`)}

    ${sect(t('tab.sistema.coverage_by_user'), coverageTable(ov))}

    ${sect(t('tab.sistema.mailprof.title'), `<div id="mail-profiles-box"></div>`)}
    ${sect(t('tab.sistema.mailadmin.title'), `<div id="mail-admin-box"></div>`)}

    ${sect(t('tab.sistema.siyuan.title'), `
      <p class="settings-note">${escHtml(t('tab.sistema.siyuan.note'))}</p>
      <div id="siyuan-notebook-list">${spinner()}</div>`)}`;

  renderMailProfiles(body.querySelector('#mail-profiles-box'));
  renderMailAdmin(body.querySelector('#mail-admin-box'));
  await loadSiyuanNotebookOwners();
}

// The INGEST PIPELINE row of the spec: dot, name, mono line with the cadence,
// last run on the right.
//
// Two deviations, both for lack of data and not for aesthetic choice.
// 1) The cadence is not per source: the ingest is ONE cron job every six hours
//    that walks all of them in a row (see Automazioni). Showing "every 6h" on
//    fourteen rows would be the same information fourteen times, presented as if
//    it were per row; the cadence sits in the note below, and in its place the
//    mono line carries the datum that really varies — type, scope and state of
//    the last run.
// 2) No «Run now» button: there is no endpoint that launches an ingest
//    (eri-brain-api's OpenAPI has /v1/ingest/overview and /v1/ingest/recent, and
//    nothing else). A button that starts nothing is worse than an absent button.
function pipeRow(s) {
  const state_ = !s.configured ? 'off'
    : s.last_error ? 'bad'
    : (s.docs === 0 && s.kind !== 'derivato') ? 'warn' : 'ok';
  const chip = state_ === 'ok' ? 'set-chip--ok' : state_ === 'warn' ? 'set-chip--warn'
    : state_ === 'bad' ? 'set-chip--bad' : '';
  return `<div class="pipe-row">
    <span class="status-dot status-${escHtml(state_)}"></span>
    <span class="pipe-main">
      <span class="pipe-name">${escHtml(s.label)}</span>
      <span class="pipe-sched"> · ${escHtml(s.kind)} · ${escHtml(t(`tab.sistema.scope.${s.scope}`, null, s.scope))}</span>
    </span>
    <span class="set-chip ${escHtml(chip)}">${escHtml(t(`tab.sistema.pipe_state.${state_}`))}</span>
    <span class="pipe-last">${escHtml(fmtAgo(s.last_completed_at))}</span>
  </div>`;
}

function splitBar(byUser) {
  const entries = Object.entries(byUser || {}).filter(([, v]) => v.chunks > 0);
  if (entries.length < 1) return '';
  const tot = entries.reduce((a, [, v]) => a + v.chunks, 0);
  return `
    <div class="split">${entries.map(([u, v]) =>
      `<i style="width:${(v.chunks / tot * 100).toFixed(1)}%;background:${userColor(u)}"
          title="${escHtml(t('tab.sistema.split_title', { user: u, chunks: n(v.chunks) }))}"></i>`).join('')}</div>
    <div class="split-legend">${entries.map(([u, v]) =>
      `<span><i style="background:${userColor(u)}"></i>${escHtml(u)} ${n(v.docs)}</span>`).join('')}</div>`;
}

function coverageTable(ov) {
  const users = [...new Set(ov.sources.flatMap(s => Object.keys(s.by_user)))].sort();
  if (!users.length) return `<div class="empty">${escHtml(t('tab.sistema.no_docs'))}</div>`;
  const active = ov.sources.filter(s => s.docs > 0);
  return `<div class="set-scroll"><table class="set-table">
    <tr><th>${escHtml(t('tab.sistema.col.source'))}</th>${users.map(u => `<th class="num">${escHtml(u)}</th>`).join('')}<th class="num">${escHtml(t('tab.sistema.col.total'))}</th></tr>
    ${active.map(s => `<tr>
      <td>${escHtml(s.icon)} ${escHtml(s.label)}</td>
      ${users.map(u => {
        const e = s.by_user[u];
        return `<td class="num">${e ? `${n(e.docs)}<span class="settings-dim"> / ${n(e.chunks)}</span>` : '<span class="settings-dim">—</span>'}</td>`;
      }).join('')}
      <td class="num"><b>${n(s.docs)}</b></td></tr>`).join('')}
    <tr><td><b>${escHtml(t('tab.sistema.col.total'))}</b></td>
      ${users.map(u => {
        const docs = active.reduce((a, s) => a + (s.by_user[u]?.docs || 0), 0);
        return `<td class="num"><b>${n(docs)}</b></td>`;
      }).join('')}
      <td class="num"><b>${n(ov.totals.docs)}</b></td></tr>
  </table></div>
  <div class="settings-note">${escHtml(t('tab.sistema.coverage_note'))}</div>`;
}

// ── SiYuan notebook ownership ────────────────────────────────────────────────
async function loadSiyuanNotebookOwners() {
  const el = S.root?.querySelector('#siyuan-notebook-list');
  if (!el) return;
  try {
    const [data, usersData] = await Promise.all([api('/v1/siyuan/notebooks'), api('/v1/users/?active=true')]);
    const users = usersData.results || [];
    const options = users.map(u =>
      `<option value="${escHtml(u.user_id)}">${escHtml(u.user_id)} — ${escHtml(u.display_name)}</option>`).join('');
    const notebooks = data.notebooks || [];
    if (!notebooks.length) {
      el.innerHTML = `<div class="settings-note">${escHtml(t('tab.sistema.siyuan.none'))}</div>`;
      return;
    }
    el.innerHTML = notebooks.map(nb => `
      <div class="settings-row settings-row--center">
        <span class="settings-key settings-strong settings-key--auto">${escHtml(nb.name)}</span>
        <select class="search-input set-select" data-siyuan-owner="${escHtml(nb.id)}"
                aria-label="${escHtml(t('tab.sistema.siyuan.owner_aria', { notebook: nb.name }))}">
          <option value="">${escHtml(t('tab.sistema.siyuan.unassigned'))}</option>${options}
        </select>
        <label class="set-inline-label">
          <input type="checkbox" data-siyuan-distill="${escHtml(nb.id)}" ${nb.distill_to_memory ? 'checked' : ''}> ${escHtml(t('tab.sistema.siyuan.distill'))}
        </label>
        <button class="btn btn-sm" data-action="save-siyuan-owner" data-notebook-id="${escHtml(nb.id)}">${escHtml(t('common.save'))}</button>
        <code class="settings-dim">${escHtml(nb.id)}</code>
      </div>`).join('');
    notebooks.forEach(nb => {
      const sel = el.querySelector(`[data-siyuan-owner="${CSS.escape(nb.id)}"]`);
      if (sel) sel.value = nb.owner_id || '';
    });
  } catch (e) {
    el.innerHTML = `<div class="settings-err">${escHtml(t('tab.sistema.siyuan.unreachable', { message: e.message }))}</div>`;
  }
}

export async function saveSiyuanNotebookOwner(notebookId) {
  const owner = S.root?.querySelector(`[data-siyuan-owner="${CSS.escape(notebookId)}"]`)?.value;
  const distill = !!S.root?.querySelector(`[data-siyuan-distill="${CSS.escape(notebookId)}"]`)?.checked;
  if (!owner) { toast(t('tab.sistema.siyuan.pick_owner')); return; }
  try {
    await api(`/v1/siyuan/notebooks/${encodeURIComponent(notebookId)}`,
      { method: 'PUT', body: { owner_id: owner, distill_to_memory: distill } });
    toast(t('tab.sistema.siyuan.saved'));
  } catch (e) { toast(t('tab.sistema.error', { message: e.message })); }
}

// ── 1c. Connettori — the catalog ─────────────────────────────────────────────
// It no longer duplicates «Sorgenti»: there one sees what each pipeline HAS
// INDEXED (documents, chunks, last run), here what the brain CAN LINK and where
// each package stands. It is the difference between the warehouse ledger and
// the suppliers' catalog, and the design makes it explicit.
//
// The credentials of the shared connectors (Paperless, SiYuan, AFFiNE) used to
// live at the bottom of the «Utenti» section. No function was removed: they were
// moved here, where the question they answer is the section's question.

// Colour of the square with the initials. The categories come from the backend
// (packages/brain_core/connectors/) and an unknown one falls back to 'other':
// a third-party connector must be able to appear in this grid without anyone
// updating this map.
const CAT_TONE = {
  ai: 'ai', documenti: 'doc', wiki: 'note', note: 'note', contatti: 'people',
  posizione: 'place', foto: 'place', salute: 'life', finanza: 'life',
  eventi: 'other', notifiche: 'other', cucina: 'life', casa: 'place', media: 'note', posta: 'people',
};

// Two letters, not one: with fourteen connectors single initials collide at
// once (Monica/Immich/Nextcloud → M/I/N, but also Paperless and hermes-push
// would end up looking alike). On a one-letter label the one there is is taken.
function catMark(label) {
  const clean = String(label || '?').replace(/[^\p{L}\p{N}]/gu, '');
  return clean.slice(0, 2) || '?';
}

function catCard(key, c, src, it) {
  const tone = CAT_TONE[c.category] || 'other';
  const configured = !!src?.configured;
  // The catalog has no `beta` flag and we do not invent one: the only two
  // conditions we can really tell apart are «linked» and «not linked», plus the
  // error of the last run if there was one.
  const linkState = src?.last_error ? 'error' : configured ? 'linked' : 'unlinked';
  let chipCls = linkState === 'error' ? 'set-chip--bad' : linkState === 'linked' ? 'set-chip--ok' : '';
  let chipText = t(`tab.sistema.cat.state_${linkState}`);
  // When integration item exists, use its state instead
  if (it) {
    chipCls = integrationChipClass(it.state);
    chipText = t(integrationStateKey(it.state));
  }
  // Where this connector is configured depends on its scope, and it is the only
  // piece of information the user cannot deduce by looking at the card.
  const target = c.category === 'ai' ? 'modelli'
    : c.scope === 'shared' ? 'servizi' : 'collegamenti';

  const itReasonHtml = it ? `<div class="cat-desc">${escHtml(integrationReason(it, t))}</div>` : '';
  const unset = it ? (it.state === 'off' || it.state === 'unavailable') : linkState === 'unlinked';
  const unlocksHtml = unset && c.unlocks ? `<div class="cat-desc cat-unlocks">${escHtml(t('tab.sistema.svc.unlocks', { text: cText(key, 'unlocks', c.unlocks) }))}</div>` : '';
  const docsHtml = unset && c.docs ? `<a class="cat-docs" href="${escHtml(c.docs)}" target="_blank" rel="noopener">${escHtml(t('tab.sistema.svc.docs'))} ↗</a>` : '';

  return `
    <div class="cat-card">
      <div class="cat-head">
        <span class="cat-mark cat-mark--${escHtml(tone)}" aria-hidden="true">${escHtml(catMark(cText(key, 'label', c.label)))}</span>
        <span class="cat-name">${escHtml(cText(key, 'label', c.label))}</span>
      </div>
      <div><span class="set-chip ${escHtml(chipCls)}">${escHtml(chipText)}</span></div>
      <div class="cat-desc">${escHtml(cText(key, 'summary', c.summary))}</div>
      ${itReasonHtml}${unlocksHtml}${docsHtml}
      <div class="cat-foot">
        <span class="cat-meta">${escHtml(t(`tab.sistema.scope.${c.scope}`, null, c.scope))} · ${escHtml(c.category ? t(`tab.sistema.cat.kind.${c.category}`, null, c.category) : '—')}</span>
        <button class="cat-cfg" data-action="set-section" data-section="${escHtml(target)}"
                data-focus="${escHtml(key)}">${escHtml(t('tab.sistema.cat.configure'))}</button>
      </div>
    </div>`;
}

async function renderConnettori(body) {
  const me = await getMe();
  const [cat, ov, intData] = await Promise.all([
    getCatalog(),
    getOverview(),
    getIntegrations(me.user_id),
  ]);
  const byKey = Object.fromEntries((ov.sources || []).map(s => [s.key, s]));
  const ints = integrationsById(intData);
  // Sorted on the translated text, like connectorsByScope: a list sorted on
  // English in an Italian page looks not sorted at all.
  const entries = Object.entries(cat).sort((a, b) => cText(a[0], 'label', a[1].label)
    .localeCompare(cText(b[0], 'label', b[1].label), lang));

  body.innerHTML = `
    ${sect(t('tab.sistema.cat.title'), `
      <p class="cat-intro">${escHtml(t('tab.sistema.cat.intro'))}</p>
      <div class="cat-grid">
        ${entries.map(([k, c]) => catCard(k, c, byKey[k], ints[k])).join('')}
        <div class="cat-slot">
          <span class="cat-slot-title">${escHtml(t('tab.sistema.cat.add'))}</span>
          <span class="cat-slot-hint">${escHtml(t('tab.sistema.cat.sdk'))}</span>
        </div>
      </div>`)}

    ${sect(t('tab.sistema.shared_svc.title'), `
      <p class="settings-note">${escHtml(t('tab.sistema.shared_svc.note'))}</p>
      <div id="shared-list">${spinner()}</div>`)}`;

  // The two `ai` connectors are not here: they have a section of their own. The
  // filter is passed explicitly and not deduced from the current section, so the
  // function stays usable by both without knowing who calls it.
  await renderSharedConnectors(body.querySelector('#shared-list'), c => c.category !== 'ai');
}

// ── 2a. Server and tools integrations ────────────────────────────────────────
export function integrationRowsHtml(items) {
  return items.map(it => {
    const noteHtml = it.note
      ? '<div class="settings-note settings-tight settings-dim">' + escHtml(it.note) + '</div>'
      : '';
    const envHtml = it.configure_at?.route === 'server.env'
      ? '<div class="settings-note settings-dim">' + escHtml(t('tab.sistema.int.server_env')) + '</div>'
      : '';
    return `<div class="svc" data-int="${escHtml(it.id)}">
      <div class="svc-head">
        <span>${escHtml(it.name)}</span>
        <span style="margin-left:auto;font-size:var(--f-xs)"><span class="set-chip ${escHtml(integrationChipClass(it.state))}">${escHtml(t(integrationStateKey(it.state)))}</span></span>
      </div>
      <div class="settings-note settings-tight">${escHtml(integrationReason(it, t))}</div>
      ${noteHtml}${envHtml}</div>`;
  }).join('');
}
