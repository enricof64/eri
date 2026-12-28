// SPDX-License-Identifier: MPL-2.0
/** System health, drawing: summary + groups as native <details> (keyboard and screen-reader friendly). */
import { escHtml } from './ui.js';
import { n, t } from './i18n.js';
import { groupServices, needsLook, summary } from './health-model.js';

const dot = st => `<span class="hl-dot" data-st="${escHtml(st)}" aria-hidden="true"></span>`;

const GROUP_LABEL = {
  core: () => t('health.group.core'), data: () => t('health.group.data'), assistant: () => t('health.group.assistant'),
  communication: () => t('health.group.communication'), files: () => t('health.group.files'),
  finance: () => t('health.group.finance'), integrations: () => t('health.group.integrations'),
  infrastructure: () => t('health.group.infrastructure'),
};
const ST_LABEL = {
  up: () => t('health.st.up'), degraded: () => t('health.st.degraded'), down: () => t('health.st.down'),
  unknown: () => t('health.st.unknown'), off: () => t('health.st.off'),
};
const groupLabel = id => (GROUP_LABEL[id] || GROUP_LABEL.infrastructure)();
const stLabel = st => (ST_LABEL[st] || ST_LABEL.unknown)();

function ago(iso) {
  if (!iso) return '';
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  if (!Number.isFinite(s)) return '';
  return s < 90 ? t('health.just_now') : s < 5400 ? t('health.min_ago', { count: Math.round(s / 60), value: n(Math.round(s / 60)) })
    : t('health.hours_ago', { count: Math.round(s / 3600), value: n(Math.round(s / 3600)) });
}

function rowHtml(s) {
  const lat = s.ms != null && s.status !== 'off' ? t('health.ms', { ms: n(s.ms) }) : '';
  const detailHtml = [
    s.what && escHtml(s.what),
    s.code && `${escHtml(t('health.code'))}: <code>${escHtml(s.code)}</code>`,
    s.lastOk && `${escHtml(t('health.last_ok'))}: ${escHtml(ago(s.lastOk))}`,
    s.checkedAt && `${escHtml(t('health.checked'))}: ${escHtml(ago(s.checkedAt))}`,
  ].filter(Boolean).join(' · ');
  return `<li class="hl-row"><details class="hl-svc"><summary>${dot(s.status)}
      <span class="hl-name">${escHtml(s.label)}</span><span class="hl-ms">${escHtml(lat)}</span>
      <span class="hl-chip" data-st="${escHtml(s.status)}">${escHtml(stLabel(s.status))}</span></summary>
      <p class="hl-detail">${detailHtml || escHtml(t('health.no_detail'))}</p></details></li>`;
}

/** `compact`: the Oggi card (only groups needing a look are open). Otherwise every group is open (Sistema). */
export function renderHealthList(h, { compact = false } = {}) {
  const s = summary(h);
  const bits = [t('health.sum.ok', { ok: n(s.up), value: n(s.total) })];
  if (s.degraded) bits.push(t('health.sum.degraded', { count: s.degraded, value: n(s.degraded) }));
  if (s.down) bits.push(t('health.sum.down', { count: s.down, value: n(s.down) }));
  if (s.off) bits.push(t('health.sum.off', { count: s.off, value: n(s.off) }));
  const groupsHtml = groupServices(h).map(g => {
    const open = (!compact || needsLook(g)) ? ' open' : '';
    const rowsHtml = g.services.map(rowHtml).join('');
    return `<details class="hl-group"${escHtml(open)}>
      <summary><span class="hl-gname">${escHtml(groupLabel(g.id))}</span>
        <span class="hl-gcount">${escHtml(n(g.up))}/${escHtml(n(g.services.length - g.off))}</span></summary>
      <ul class="hl-list">${rowsHtml}</ul></details>`;
  }).join('');
  return { tone: s.tone, text: bits.join(' · '),
           html: `<p class="hl-sum" role="status" data-tone="${escHtml(s.tone)}">${escHtml(bits.join(' · '))}</p>${groupsHtml}` };
}
