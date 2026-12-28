// SPDX-License-Identifier: MPL-2.0
/** Impostazioni → Panoramica: service health, ingest totals, memories per user. */
import { RAG, api } from '../api.js';
import { escHtml } from '../ui.js';
import { state } from '../app.js';
import { n, t } from '../i18n.js';
import { renderHealthList } from '../health-ui.js';
import { fmtAgo, fmtDt, getOverview, sect, userColor } from './core.js';

// Live liveness probe: never trust the cache, give up after 4s.
async function probe(url, opts = {}) {
  try {
    const ctl = new AbortController();
    // `timer`, not `t`: `t` is the translation function imported at the top, and a
    // local shadow is exactly the collision app.js documents having already paid
    // for once.
    const timer = setTimeout(() => ctl.abort(), 4000);
    const r = await fetch(url, { cache: 'no-store', signal: ctl.signal, ...opts });
    clearTimeout(timer);
    return r.ok;
  } catch { return false; }
}

// ── 1. Panoramica ────────────────────────────────────────────────────────────
// The state of the services comes from GET /v1/health/services (the 30/07
// endpoint), which queries eight of them — including Postgres, SiYuan,
// brain-assist, Monica and the reranker, which the browser cannot even reach —
// and returns the latency in ms. Before, the tab did three fetches from the
// browser and covered three out of eight: a backend with an unreachable Postgres
// showed as "all green", because nobody asked Postgres.
//
// The fallback to the three local probes stays, and not out of generic caution:
// images are updated one at a time, and a new dashboard against an old eri-brain-api
// gets 404 on that endpoint. Without a fallback the section's most important
// card would stay empty precisely during an update.
async function serviceStatus() {
  try {
    const d = await api('/v1/health/services');
    if (Array.isArray(d?.services) && d.services.length) return d.services;
  } catch { /* older backend: falls back below */ }
  const [memOk, ragOk] = await Promise.all([
    probe('/api/health'),
    probe(`${RAG}/sources?user_id=${encodeURIComponent(state.user || state.primary || 'owner')}`),
  ]);
  return [
    { name: 'eri-brain-api', ok: memOk },
    { name: 'eri-rag-api', ok: ragOk },
  ];
}

export async function renderPanoramica(body) {
  const [ov, services] = await Promise.all([getOverview(), serviceStatus()]);

  const d = ov.distill_totals || {};
  const failed = d.failed || 0;
  const queued = d.queued || 0;
  const mute = ov.sources.filter(s => s.configured && s.docs === 0 && s.kind !== 'derivato');
  const never = ov.sources.filter(s => !s.configured);
  const down = services.filter(s => s.status ? s.status === 'down' : !s.ok).map(s => s.label || s.name);

  const kpi = (num, lbl, cls = '') =>
    `<div class="kpi ${escHtml(cls)}"><div class="kpi-num">${escHtml(num)}</div><div class="kpi-lbl">${escHtml(lbl)}</div></div>`;

  const alerts = [];
  for (const name of down)
    alerts.push(['bad', t('tab.sistema.alert.service_down', { service: name })]);
  if (failed)  alerts.push(['warn', t('tab.sistema.alert.distill_failed', { count: failed })]);
  // `count` for the plural and `total` already formatted for the figure:
  // interpolating the raw number would skip the thousands separators (docs/i18n.md §3).
  if (queued)  alerts.push(['warn', t('tab.sistema.alert.distill_queued', { count: queued, total: n(queued) })]);
  for (const src of mute)
    alerts.push(['warn', t('tab.sistema.alert.source_mute', { source: src.label })]);
  for (const src of never)
    alerts.push(['off', t('tab.sistema.alert.source_never', { source: src.label })]);

  body.innerHTML = `
    <div class="kpi-strip">
      ${kpi(n(ov.totals.docs), t('tab.sistema.kpi.docs'))}
      ${kpi(n(ov.totals.chunks), t('tab.sistema.kpi.chunks'))}
      ${kpi(n(ov.totals.memories), t('tab.sistema.kpi.memories'))}
      ${kpi(n(queued), t('tab.sistema.kpi.queued'), queued ? 'kpi--warn' : '')}
      ${kpi(n(failed), t('tab.sistema.kpi.failed'), failed ? 'kpi--bad' : '')}
    </div>

    ${sect(t('tab.sistema.todo'), `<ul class="set-todo">${alerts.length ? alerts.map(([lvl, msg]) =>
      `<li class="set-todo-row"><span class="tdot" data-tone="${lvl === 'bad' ? 'rose' : lvl === 'warn' ? 'amber' : ''}" aria-hidden="true"></span>${escHtml(msg)}</li>`).join('')
      : `<li class="set-todo-row set-todo-row--ok"><span class="tdot" data-tone="aqua" aria-hidden="true"></span>${escHtml(t('tab.sistema.no_issues'))}</li>`}</ul>`)}

    ${sect(t('tab.sistema.services'), (services.some(x => x.status) ? renderHealthList({ services }).html : services.map(serviceRow).join('')) + `
      <div class="svc-row">
        <span class="svc-row-name">${escHtml(t('tab.sistema.last_ingest'))}</span>
        <span class="svc-row-val">${escHtml(fmtAgo(lastRun(ov)))}</span>
        <span class="set-chip">${escHtml(fmtDt(lastRun(ov)))}</span>
      </div>`)}

    ${recentFailures(ov)}

    ${sect(t('tab.sistema.memories_by_user'), memoriesTable(ov))}

    <div class="settings-note">${escHtml(t('tab.sistema.numbers_note'))}</div>`;
}

// Dot, mono name, mono value, status chip bordered in the colour: it is the
// SERVICES row of the spec. `ms` is missing on the fallback, and then the column
// disappears instead of showing a zero that would look like a measured latency.
function serviceRow(s) {
  const ok = !!s.ok;
  return `<div class="svc-row">
    <span class="svc-row-name"><span class="status-dot status-${ok ? 'ok' : 'bad'}"></span>${escHtml(s.name)}</span>
    <span class="svc-row-val">${escHtml(typeof s.ms === 'number' ? t('tab.sistema.latency_ms', { ms: n(s.ms) }) : '')}</span>
    <span class="sbadge" data-tone="${ok ? 'aqua' : 'rose'}">${escHtml(t(ok ? 'tab.sistema.online' : 'tab.sistema.offline').toUpperCase())}</span>
  </div>`;
}

// `recent_failures` has always been in the /v1/ingest/overview payload and no
// screen showed it: one saw «24 failed distillations» without ever being able to
// know WHY. The error message is the only thing that makes that number
// actionable, and it is the case where adding a box is worth it.
function recentFailures(ov) {
  const fails = Array.isArray(ov.recent_failures) ? ov.recent_failures.slice(0, 8) : [];
  if (!fails.length) return '';
  return sect(t('tab.sistema.recent_failures'), fails.map(f => `
    <div class="settings-row">
      <span class="settings-key settings-mono">${escHtml(f.source || '—')}</span>
      <span class="settings-val">
        <span class="settings-err">${escHtml(String(f.error || '').slice(0, 300))}</span>
        <span class="settings-dim"> · ${escHtml(fmtAgo(f.at))}</span>
      </span>
    </div>`).join(''));
}

function lastRun(ov) {
  const ts = ov.sources.map(s => s.last_completed_at).filter(Boolean).sort();
  return ts.length ? ts[ts.length - 1] : null;
}

function memoriesTable(ov) {
  const byUser = ov.memories_by_user || {};
  const uids = Object.keys(byUser).sort();
  if (!uids.length) return `<div class="settings-row"><span class="settings-val">${escHtml(t('tab.sistema.no_memories'))}</span></div>`;
  const types = ['memory', 'journal', 'coding_session'];
  return `<div class="set-scroll"><table class="set-table">
    <tr><th>${escHtml(t('tab.sistema.col.user'))}</th>${types.map(ty => `<th class="num">${escHtml(t(`tab.sistema.memtype.${ty}`))}</th>`).join('')}
        <th class="num">${escHtml(t('tab.sistema.col.total'))}</th><th class="num">${escHtml(t('tab.sistema.col.superseded'))}</th></tr>
    ${uids.map(u => {
      const e = byUser[u];
      return `<tr><td><span class="status-dot" style="background:${userColor(u)}"></span>${escHtml(u)}</td>
        ${types.map(ty => `<td class="num">${n(e.by_type[ty] || 0)}</td>`).join('')}
        <td class="num"><b>${n(e.total)}</b></td>
        <td class="num settings-dim">${n(e.superseded)}</td></tr>`;
    }).join('')}
  </table></div>
  <div class="settings-note">${escHtml(t('tab.sistema.superseded_note'))}</div>`;
}
