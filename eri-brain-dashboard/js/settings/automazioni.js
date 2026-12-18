// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → Automazioni: host cron jobs, ingest hour, extraction limits, install paths. */
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { copyable, row, sect } from './core.js';
import { renderInstanceFields } from './instance-fields.js';

// ── 5. Automazioni ───────────────────────────────────────────────────────────
// The spec wants a grid of cards with a switch per automation. The switch is
// there and drawn as the design asks, but it is DISABLED and always on, because
// these ten entries are host cron jobs: they live in crontab and in compose, and
// eri-brain-api has no (and must not have an) endpoint to switch off an operating
// system cron. A switch that moves without switching anything off would be a
// lie in a settings page; a disabled one with a title explaining where to really
// change it is the same information, true.
const CRON_JOBS = ['ingest', 'backup', 'consolidation',
  'graph', 'code_graph', 'hygiene', 'digest', 'health', 'drill', 'sessions'];

function autoCard(job) {
  return `<div class="auto-card">
    <div class="auto-head">
      <span class="auto-name">${escHtml(t(`tab.sistema.cron.${job}`))}</span>
      <button class="sb-toggle" type="button" aria-pressed="true" disabled
              title="${escHtml(t('tab.sistema.cron.readonly'))}"
              aria-label="${escHtml(t('tab.sistema.cron.readonly'))}"><i></i></button>
    </div>
    <div class="auto-sched">${escHtml(t(`tab.sistema.cron.${job}_v`))}</div>
  </div>`;
}

// The ingest time is the only editable entry of the schedule, and it is
// editable because it is the only one that truly touches the user: while the
// ingest grinds, the model's generation drops from 58 to 24 tok/s — the two
// share the GPU's memory bandwidth. Moving it to the night is the difference
// between an ERI that answers in 10 seconds and one that takes 25.
// The other entries stay read-only: they live in the system cron, and showing
// them editable when they are not would be worse than not showing them.
async function renderIngestHour(host) {
  if (!host) return;
  let cfg = { hour: '1' };
  try { cfg = await api('/v1/settings/ingest'); } catch { /* defaults below */ }
  host.innerHTML = `
    <label class="settings-field">
      <span>${escHtml(t('tab.sistema.cron.ingest_hour'))}</span>
      <input id="ingest-hour" type="text" inputmode="numeric" size="8"
             value="${escHtml(String(cfg.hour ?? '1'))}">
    </label>
    <button id="ingest-hour-save" class="sb-btn" type="button">
      ${escHtml(t('common.save'))}</button>
    <div class="settings-note">${escHtml(t('tab.sistema.cron.ingest_hour_note'))}</div>`;
  host.querySelector('#ingest-hour-save')?.addEventListener('click', async (ev) => {
    const btn = ev.currentTarget;
    const hour = host.querySelector('#ingest-hour')?.value?.trim() || '';
    btn.disabled = true;
    try {
      await api('/v1/settings/ingest', { method: 'PATCH', body: { hour } });
      toast(t('tab.sistema.cron.ingest_hour_saved'));
    } catch (e) {
      // The server's message says *why* it was rejected (the allowed hours):
      // showing it instead of a generic "error" avoids the round of blind attempts.
      // The real validation stays in the server anyway.
      toast(errMessage(e));
    } finally {
      btn.disabled = false;
    }
  });
}

// Limits of the document extraction job (brain-assist, SPEC §120): how many
// documents at most and how many tokens per document. Same rule as the other
// ERI settings, web first: an empty field = "use the environment/the default"
// (shown as a placeholder), not zero.
async function renderExtractLimits(host) {
  if (!host) return;
  let cfg = { max_docs: null, max_tokens_doc: null, defaults: { max_docs: 200, max_tokens_doc: 24000 } };
  try { cfg = await api('/v1/settings/extract'); } catch { /* defaults below */ }
  const defaults = cfg.defaults || { max_docs: 200, max_tokens_doc: 24000 };
  host.innerHTML = `
    <label class="settings-field">
      <span>${escHtml(t('tab.sistema.cron.extract_max_docs'))}</span>
      <input id="extract-max-docs" type="number" inputmode="numeric" min="1" max="500" size="8"
             placeholder="${escHtml(String(defaults.max_docs))}"
             value="${cfg.max_docs == null ? '' : escHtml(String(cfg.max_docs))}">
    </label>
    <label class="settings-field">
      <span>${escHtml(t('tab.sistema.cron.extract_max_tokens_doc'))}</span>
      <input id="extract-max-tokens-doc" type="number" inputmode="numeric" min="1000" max="100000" size="8"
             placeholder="${escHtml(String(defaults.max_tokens_doc))}"
             value="${cfg.max_tokens_doc == null ? '' : escHtml(String(cfg.max_tokens_doc))}">
    </label>
    <button id="extract-limits-save" class="sb-btn" type="button">
      ${escHtml(t('common.save'))}</button>
    <div class="settings-note">${escHtml(t('tab.sistema.cron.extract_note'))}</div>`;
  host.querySelector('#extract-limits-save')?.addEventListener('click', async (ev) => {
    const btn = ev.currentTarget;
    const docsRaw = host.querySelector('#extract-max-docs')?.value?.trim() || '';
    const tokRaw = host.querySelector('#extract-max-tokens-doc')?.value?.trim() || '';
    btn.disabled = true;
    try {
      await api('/v1/settings/extract', {
        method: 'PATCH',
        body: { max_docs: docsRaw === '' ? null : Number(docsRaw),
                max_tokens_doc: tokRaw === '' ? null : Number(tokRaw) },
      });
      toast(t('tab.sistema.cron.extract_saved'));
    } catch (e) {
      // As for the ingest time: the server's message states the allowed range, the
      // real validation stays there.
      toast(errMessage(e));
    } finally {
      btn.disabled = false;
    }
  });
}

export function renderAutomazioni(body) {
  body.innerHTML = `
    ${sect(t('tab.sistema.cron.title'), `
      <div class="auto-grid">${CRON_JOBS.map(autoCard).join('')}</div>
      <div id="ingest-hour-box" class="settings-inline"></div>
      <div class="settings-note">${escHtml(t('tab.sistema.cron.readonly'))}</div>
      <h4>${escHtml(t('tab.sistema.cron.extract_title'))}</h4>
      <div id="extract-limits-box" class="settings-inline"></div>`)}

    ${sect(t('tab.sistema.modes.title'), `<div class="settings-note">${escHtml(t('tab.sistema.modes.intro'))}</div><div id="modes-box"></div>`)}

    ${sect(t('tab.sistema.routing.title'), `
      ${row('Nextcloud', t('tab.sistema.routing.nextcloud'))}
      ${row('Paperless', t('tab.sistema.routing.paperless'))}
      ${row('AFFiNE', escHtml(t('tab.sistema.routing.affine')))}
      ${row('SiYuan', t('tab.sistema.routing.siyuan'))}
      ${row(escHtml(t('tab.sistema.routing.markdown_mirror')), '<span data-path="markdown_dir">…</span>')}
      <div class="settings-note">${escHtml(t('tab.sistema.routing.note'))}</div>`)}

    ${sect(t('tab.sistema.paths.title'), `
      ${row('Compose', '<span data-path="compose_dir">…</span>')}
      ${row(escHtml(t('tab.sistema.paths.services')), '<span data-path="install_dir">…</span>')}
      ${row(escHtml(t('tab.sistema.paths.env')), escHtml(t('tab.sistema.paths.env_v')))}
      <div class="settings-note">${escHtml(t('tab.sistema.paths.note'))}</div>`)}`;
  renderInstanceFields(body.querySelector('#modes-box'), { page: 'automations' });
  renderIngestHour(body.querySelector('#ingest-hour-box'));
  renderExtractLimits(body.querySelector('#extract-limits-box'));
  renderInstallPaths(body);
}

// The host paths used to be hard-wired to the author's. Now the plant declares
// them (BRAIN_INSTALL_DIR, BRAIN_COMPOSE_DIR, BRAIN_MARKDOWN_DIR on eri-brain-api)
// and GET /v1/system/paths returns them; empty = «not set».
async function renderInstallPaths(body) {
  let p = {};
  try { p = await api('/v1/system/paths'); } catch { /* stays «not set» */ }
  body.querySelectorAll('[data-path]').forEach(el => {
    const v = p?.[el.dataset.path] || '';
    el.outerHTML = v ? copyable(v)
      : `<span class="settings-dim">${escHtml(t('tab.sistema.paths.unset'))}</span>`;
  });
}
