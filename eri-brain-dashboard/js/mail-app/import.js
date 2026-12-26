// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), «mail from a file»: the pure parts. The state of an import as the page shows it, the resumable chunk loop
 * and the markup of the settings section. No browser global is read at import time; the transport (`api`) is injected, so the node tests
 * drive the whole upload with a fake server. Only numbers, states and stable codes ever reach the markup: no file name, no subject, no
 * address (the server never sends them, and this file never asks for them).
 * Contract: docs/dev/eri-mail-import.md.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { messageHtml, skeletonHtml, errorHtml } from './states.js';
import { bigSize } from '../mail/copy-model.js';

export const TYPES = ['mbox', 'zip', 'eml'];
export const ACCEPT = '.mbox,.mbx,.zip,.eml';
const LIVE = ['planning', 'running'];

export function blankState() {
  return { enabled: null, loading: false, error: '', limits: null, imports: [], uploading: {}, busy: {}, form: { mailbox: '', label: '', include_junk: false, keep_raw: true }, message: '' };
}

/** What the page needs to know about one import (a row of `GET /import`). */
export function facts(j) {
  const size = Number(j.size) || 0, got = Number(j.received) || 0;
  const rep = j.report || null;
  const prog = j.progress || null;
  const pct = size ? Math.min(100, Math.floor((got / size) * 100)) : 0;
  const base = { id: j.id, phase: j.phase, pct, size, received: got, report: rep, progress: prog, error: j.error || '', mailbox: j.mailbox || '', token: j.confirm_token || '' };
  switch (j.phase) {
    case 'uploading': return { ...base, stage: 'upload', canResume: true, canDiscard: true };
    case 'uploaded': return { ...base, stage: 'ready', canCheck: true, canDiscard: true };
    case 'planning': return { ...base, stage: 'check', canCancel: true };
    case 'planned': return { ...base, stage: 'confirm', canConfirm: !!j.confirm_token && !!rep && rep.new > 0, canCheck: true, canDiscard: true };
    case 'running': return { ...base, stage: 'run', canCancel: true };
    case 'stopped': return { ...base, stage: 'stopped', canConfirm: !!j.confirm_token, canDiscard: true };
    case 'done': return { ...base, stage: 'done', canDiscard: true };
    default: return { ...base, stage: 'problem', canCheck: ['canceled', 'interrupted', 'plan_failed', 'failed'].includes(j.phase) && size > 0 && got >= size, canDiscard: true };
  }
}

export const isLive = j => LIVE.includes(j.phase);
export const anyLive = list => (list || []).some(isLive);

/** The extension rule the server applies, so the page can say no before the first byte. `.pst` gets its own message. */
export function kindOf(name) {
  const ext = String(name || '').toLowerCase().split('.').pop();
  if (ext === 'pst' || ext === 'ost') return 'pst';
  if (ext === 'mbox' || ext === 'mbx') return 'mbox';
  return ext === 'zip' || ext === 'eml' ? ext : '';
}

/**
 * Upload `file` from where the server is (`job.received`), one chunk per call. A 409 `import.bad_offset` carries the server's own offset
 * and the loop continues from there (a lost reply, a second tab); a network failure is retried with a growing pause, then the error
 * goes to the caller, who can start again from the same offset. `file` needs `size` and `slice(a, b)`.
 */
export async function uploadFile({ api, file, job, chunk = 8 * 1024 * 1024, onProgress = () => {}, signal, retries = 4, sleep = ms => new Promise(r => setTimeout(r, ms)) }) {
  let off = Number(job.received ?? job.offset ?? 0) || 0;
  let fails = 0, last = null;
  while (off < file.size) {
    if (signal && signal.aborted) throw Object.assign(new Error('aborted'), { name: 'AbortError' });
    const end = Math.min(off + chunk, file.size);
    try {
      last = await api.chunk(job.id, off, file.slice(off, end), { signal });
      off = Number(last.offset);
      fails = 0;
      onProgress(off, file.size);
    } catch (e) {
      if (e && e.name === 'AbortError') throw e;
      if (e && e.code === 'import.bad_offset' && e.data && Number.isInteger(e.data.offset) && e.data.offset !== off) { off = e.data.offset; continue; }
      const transient = e && (e.status === 0 || e.status === 502 || e.status === 503 || e.status === 504);
      if (!transient || ++fails > retries) throw e;
      await sleep(Math.min(8000, 500 * 2 ** fails));
    }
  }
  return last;
}

// ── markup ───────────────────────────────────────────────────────────────────

const stat = (h, k, n) => `<li><b>${Number(n)}</b> <span>${escHtml(h.t(`mail.app.import.stat.${k}`))}</span></li>`;

export function reportHtml(h, r) {
  const itemsList = [stat(h, 'messages', r.messages), stat(h, 'new', r.new), stat(h, 'duplicate', (r.duplicate_in_store || 0) + (r.duplicate_in_file || 0))];
  if (r.skipped_junk) itemsList.push(stat(h, 'junk', r.skipped_junk));
  if (r.too_large) itemsList.push(stat(h, 'too_large', r.too_large));
  if (r.unreadable) itemsList.push(stat(h, 'unreadable', r.unreadable));
  const itemsHtml = itemsList.join('');
  const rangeHtml = r.oldest && r.newest ? `<p class="ma-muted">${escHtml(h.t('mail.app.import.range', { from: r.oldest, to: r.newest }))}</p>` : '';
  const sizeHtml = r.bytes_new ? `<p class="ma-muted">${escHtml(h.t('mail.app.import.needs', { size: bigSize(r.bytes_new) }))}</p>` : '';
  const labelsHtml = r.labels_distinct ? `<p class="ma-muted">${escHtml(h.t('mail.app.import.labels', { n: r.labels_distinct }))}</p>` : '';
  return `<ul class="ma-import-stats">${itemsHtml}</ul>${rangeHtml}${sizeHtml}${labelsHtml}`;
}

function progressBar(h, pct, label) {
  return `<progress class="ma-prog" max="100" value="${Number(pct)}" aria-label="${escHtml(label)}">${Number(pct)}%</progress>`;
}

const btn = (act, id, label, cls = '') => `<button type="button" class="ma-btn${cls ? ' ' + cls : ''}" data-import="${escHtml(act)}" data-id="${escHtml(id)}">${escHtml(label)}</button>`;

function formHtml(h, st, f) {
  const targets = st.fileBoxes || [];
  const optsHtml = `<option value=""${f.mailbox === '' ? ' selected' : ''}>${escHtml(h.t('mail.app.import.new_archive'))}</option>` +
    targets.map(a => `<option value="${escHtml(a.id)}"${a.id === f.mailbox ? ' selected' : ''}>${escHtml(st.hidden ? '••••••' : a.label)}</option>`).join('');
  return `<fieldset class="ma-import-form"><legend>${escHtml(h.t('mail.app.import.options'))}</legend>` +
    `<label class="ma-field"><span>${escHtml(h.t('mail.app.import.target'))}</span><select data-import-field="mailbox">${optsHtml}</select></label>` +
    (f.mailbox ? '' : `<label class="ma-field"><span>${escHtml(h.t('mail.app.import.label'))}</span><input type="text" maxlength="60" data-import-field="label" value="${escHtml(f.label)}" placeholder="${escHtml(h.t('mail.app.import.label_ph'))}"></label>`) +
    `<label class="ma-switch"><input type="checkbox" data-import-field="include_junk"${f.include_junk ? ' checked' : ''}> <span>${escHtml(h.t('mail.app.import.junk'))}</span></label>` +
    `<label class="ma-switch"><input type="checkbox" data-import-field="keep_raw"${f.keep_raw ? ' checked' : ''}> <span>${escHtml(h.t('mail.app.import.keep_raw'))}</span></label></fieldset>`;
}

export function jobCardHtml(h, st, j) {
  const f = facts(j);
  const up = st.uploading[f.id];
  const sent = up ? up.sent : f.received;
  const pct = up && f.size ? Math.min(100, Math.floor((up.sent / f.size) * 100)) : f.pct;
  const titleHtml = `<header><div><h3>${escHtml(h.t(`mail.app.import.stage.${f.stage}`))}</h3><p class="ma-muted">${escHtml(h.t('mail.app.import.size', { size: bigSize(f.size) }))}</p></div></header>`;
  let bodyHtml = '', btnsHtml = '';
  if (f.stage === 'upload') {
    bodyHtml = progressBar(h, pct, h.t('mail.app.import.stage.upload')) + `<p class="ma-muted">${escHtml(h.t('mail.app.import.sent', { sent: bigSize(sent), total: bigSize(f.size) }))}</p>` +
      (up ? '' : `<p class="ma-muted">${escHtml(h.t('mail.app.import.resume_hint'))}</p><label class="ma-btn"><input type="file" class="ma-sr" accept="${escHtml(ACCEPT)}" data-import-resume="${escHtml(f.id)}"><span>${escHtml(h.t('mail.app.import.resume'))}</span></label>`);
    btnsHtml = up ? btn('abort', f.id, h.t('mail.app.import.pause')) : '';
  } else if (f.stage === 'ready') {
    bodyHtml = formHtml(h, st, st.form);
    btnsHtml = btn('plan', f.id, h.t('mail.app.import.check'), 'ma-primary');
  } else if (f.stage === 'check') {
    const p = f.progress;
    bodyHtml = `<progress class="ma-prog" aria-label="${escHtml(h.t('mail.app.import.stage.check'))}"></progress>` + (p ? `<p class="ma-muted">${escHtml(h.t('mail.app.import.read_n', { n: p.messages }))}</p>` : '');
  } else if (f.stage === 'confirm') {
    const r = f.report;
    bodyHtml = `<p>${escHtml(h.t('mail.app.import.nothing_yet'))}</p>${r ? reportHtml(h, r) : ''}` + (f.canConfirm ? '' : `<p class="ma-muted">${escHtml(h.t('mail.app.import.nothing_new'))}</p>`);
    btnsHtml = (f.canConfirm ? btn('start', f.id, h.t('mail.app.import.confirm', { n: r.new }), 'ma-primary') : '') + btn('plan', f.id, h.t('mail.app.import.check_again'));
  } else if (f.stage === 'run') {
    const p = f.progress;
    bodyHtml = `<progress class="ma-prog" aria-label="${escHtml(h.t('mail.app.import.stage.run'))}"></progress>` + (p ? `<p class="ma-muted">${escHtml(h.t('mail.app.import.stored_n', { n: p.new, read: p.messages }))}</p>` : '');
  } else if (f.stage === 'stopped') {
    bodyHtml = `<p role="status">${escHtml(h.t(`mail.app.import.stopped.${/disk_low$/.test(f.error) ? 'disk_low' : /quota_reached$/.test(f.error) ? 'quota' : 'other'}`))}</p>${f.report ? reportHtml(h, f.report) : ''}`;
    btnsHtml = (f.canConfirm ? btn('start', f.id, h.t('mail.app.import.continue'), 'ma-primary') : '');
  } else if (f.stage === 'done') {
    bodyHtml = `<p role="status">${icon('check_circle')} ${escHtml(h.t('mail.app.import.done'))}</p>${f.report ? reportHtml(h, f.report) : ''}`;
  } else {
    const code = f.phase === 'canceled' ? 'canceled' : (/^import\.[a-z_]+$/.test(f.error) || f.error === 'mail.store_unavailable' ? f.error.replace(/^import\./, '').replace('.', '_') : 'failed');
    bodyHtml = `<p role="alert">${escHtml(h.t(`mail.app.import.problem.${['pst_unsupported', 'bad_archive', 'archive_too_large', 'interrupted', 'canceled', 'not_found', 'mail_store_unavailable'].includes(code) ? code : 'failed'}`))}</p>` + (f.report ? reportHtml(h, f.report) : '');
    btnsHtml = f.canCheck ? btn('plan', f.id, h.t('mail.app.import.check_again'), 'ma-primary') : '';
  }
  if (f.canCancel) btnsHtml += btn('cancel', f.id, h.t('mail.app.import.cancel'));
  if (f.canDiscard && !(st.uploading[f.id])) btnsHtml += btn('discard', f.id, h.t(f.stage === 'done' ? 'mail.app.import.clear' : 'mail.app.import.discard'), 'ma-ghost');
  const busyHtml = st.busy[f.id] ? ' aria-busy="true"' : '';
  return `<article class="ma-card ma-import-job" data-import-job="${escHtml(f.id)}" data-stage="${escHtml(f.stage)}"${busyHtml}>${titleHtml}${bodyHtml}<div class="ma-card-btns">${btnsHtml}</div></article>`;
}

export function importPageHtml(h, st) {
  const head = `<div class="ma-set-head"><h2>${escHtml(h.t('mail.app.set.nav.import'))}</h2></div>`;
  if (st.error) return head + errorHtml(h, st.error);
  if (st.loading && st.enabled === null) return head + skeletonHtml(h, 3);
  if (st.enabled === false) return head + messageHtml(h, { kind: 'info', title: h.t('mail.app.import.off_title'), body: h.t('mail.app.import.off_body') });
  const max = st.limits ? bigSize(st.limits.max_bytes) : '';
  const intro = `<p class="ma-muted">${escHtml(h.t('mail.app.import.intro'))}</p><p class="ma-muted">${escHtml(h.t('mail.app.import.formats', { max }))}</p><p class="ma-muted">${icon('info')} ${escHtml(h.t('mail.app.import.pst'))}</p>`;
  const pick = `<label class="ma-btn ma-primary ma-import-pick"><input type="file" class="ma-sr" accept="${escHtml(ACCEPT)}" data-import-file><span>${escHtml(h.t('mail.app.import.choose'))}</span></label>`;
  const msg = st.message ? `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(h.t(`mail.app.import.err.${st.message}`))}</span></p>` : '';
  const jobs = st.imports.map(j => jobCardHtml(h, st, j)).join('');
  return head + intro + msg + pick + (jobs || `<p class="ma-muted">${escHtml(h.t('mail.app.import.none'))}</p>`);
}

/** The words for a refusal code of the server (the page says it, the server's English is for logs). */
export const ERR_KEYS = ['pst_unsupported', 'bad_type', 'too_big', 'no_space', 'pending', 'busy', 'server_busy', 'confirm_required', 'not_planned', 'not_uploaded', 'network', 'wrong_file', 'generic'];
export function errMessage(e) {
  const c = String((e && e.code) || '').replace(/^import\./, '').replace(/^too_many$/, 'pending');
  if (e && e.status === 0) return 'network';
  return ERR_KEYS.includes(c) ? c : 'generic';
}
