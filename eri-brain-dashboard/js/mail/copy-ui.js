// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail, the «Copy of this mailbox» screen (SPEC §941.3-§941.4): where the mail is kept, the plan to confirm before a mode
 * changes, the backfill job with its controls, the limits, the export and the delete. Loading, empty and error states, progress as
 * text as well as a bar, every control a real button. Every request is the person's own; nothing here writes to the provider.
 *
 * `mountCopy(root, { client, t, doc, win, box, onChange })` -> `{ refresh, destroy }`. `onChange()` tells the page the mailbox
 * changed (its mode, its job) so the sidebar badges follow.
 */
import { makeEl, stateBox } from './dom.js';
import * as C from './copy-model.js';
import { exportUrl } from './client.js';

export function mountCopy(root, { client, t, doc = document, win = window, box, onChange = () => {} }) {
  const h = makeEl(doc);
  const { el } = h;
  const st = { loading: true, error: '', box, job: null, plan: null, target: '', estimate: null, busy: false, exp: null, msg: '', confirmDelete: '' };
  let timer = null, destroyed = false;
  const errText = e => t(`tab.posta.copy.error.${['store_unavailable', 'job_exists', 'confirm_invalid', 'unsupported', 'export_needs_full', 'confirm_label', 'job_state', 'job_mode', 'needs_reauth', 'rate_limited'].includes(String(e.code || '').replace('mail.', '')) ? String(e.code).replace('mail.', '') : 'generic'}`);

  async function load() {
    st.loading = true; draw();
    try {
      const d = await client.mailboxes();
      st.box = (d.mailboxes || []).find(m => m.id === box.id) || st.box;
      st.job = (await client.latestJob(box.id)).job || null;
      st.error = '';
    } catch (e) { st.error = errText(e); }
    st.loading = false; draw(); schedule();
  }
  function schedule() {
    win.clearTimeout(timer);
    if (!destroyed && C.watching(st.job)) timer = win.setTimeout(async () => {
      try { st.job = await client.job(box.id, st.job.id); st.error = ''; } catch (e) { st.error = errText(e); }
      draw(); schedule(); if (!C.watching(st.job)) onChange();
    }, 2000);
  }
  async function act(fn) {
    st.busy = true; st.msg = ''; draw();
    try { await fn(); st.error = ''; } catch (e) { st.error = errText(e); }
    st.busy = false; draw(); schedule();
  }

  // ── mode ──────────────────────────────────────────────────────────────────
  async function chooseMode(id) {
    if (st.busy || id === st.box.mode) return;
    st.target = id; st.plan = null;
    await act(async () => {
      try { const r = await client.settings(box.id, { mode: id }); st.box = { ...st.box, mode: r.mode }; st.target = ''; onChange(); }
      catch (e) {
        if (e && e.code === 'mail.confirm_required' && e.data) st.plan = { facts: C.planFacts(e.data.plan), token: e.data.confirm_token };
        else { st.target = ''; throw e; }
      }
    });
  }
  async function confirmPlan() {
    const { token } = st.plan; const id = st.target;
    await act(async () => {
      const r = await client.settings(box.id, { mode: id, confirm_token: token });
      st.box = { ...st.box, mode: r.mode }; st.plan = null; st.target = '';
      st.job = (await client.latestJob(box.id)).job || null;
      onChange();
    });
  }

  // ── pieces ────────────────────────────────────────────────────────────────
  function planView() {
    const f = st.plan.facts;
    const lines = [t('tab.posta.copy.plan.title', { from: t(`tab.posta.mode.${f.from}`), to: t(`tab.posta.mode.${f.to}`) })];
    if (f.deleteMessages || f.deleteBytes) lines.push(t('tab.posta.copy.plan.deletes', { n: f.deleteMessages, size: C.bigSize(f.deleteBytes) }));
    if (f.deleteBlobs) lines.push(t('tab.posta.copy.plan.frees', { n: f.deleteBlobs, size: C.bigSize(f.deleteBytes) }));
    if (f.startJob && f.estimate) {
      const e = f.estimate; const eta = e.eta;
      lines.push(t('tab.posta.copy.plan.estimate', { n: e.messages, size: C.bigSize(e.bytes), free: C.bigSize(e.free) }));
      if (e.ci) lines.push(t('tab.posta.copy.plan.range', { lo: C.bigSize(e.ci[0]), hi: C.bigSize(e.ci[1]) }));
      if (eta) lines.push(t(`tab.posta.copy.plan.eta.${eta.unit}`, { n: eta.n }));
      lines.push(t('tab.posta.copy.plan.nostart'));
    }
    if (f.to === 'live') lines.push(t('tab.posta.copy.plan.provider_untouched'));
    return el('div', { class: 'pm-plan', role: 'alertdialog', 'aria-label': t('tab.posta.copy.plan.aria') },
      el('ul', {}, lines.map(x => el('li', { text: x }))),
      el('div', { class: 'pm-actions' },
        el('button', { type: 'button', class: 'btn' + (f.destructive ? ' btn-danger' : ' btn-primary'), disabled: st.busy ? '' : null, onclick: confirmPlan, text: t(f.destructive ? 'tab.posta.copy.plan.confirm_delete' : 'tab.posta.copy.plan.confirm') }),
        el('button', { type: 'button', class: 'btn', onclick: () => { st.plan = null; st.target = ''; draw(); }, text: t('tab.posta.cancel') })));
  }

  function modeSection() {
    const choices = C.modeChoices(st.box);
    const fs = el('fieldset', { class: 'pm-modes' }, el('legend', { text: t('tab.posta.copy.mode') }));
    for (const c of choices) {
      fs.appendChild(el('label', { class: 'pm-mode' + (c.current ? ' on' : '') + (c.enabled ? '' : ' off') },
        el('input', { type: 'radio', name: 'pm-mode', value: c.id, checked: c.current ? '' : null, disabled: c.enabled && !st.busy ? null : '', onchange: () => chooseMode(c.id) }),
        el('span', { class: 'pm-mode-name', text: t(`tab.posta.mode.${c.id}`) }),
        el('span', { class: 'pm-mode-desc', text: t(`tab.posta.copy.mode_desc.${c.id}`) + (c.enabled ? '' : ' ' + t('tab.posta.copy.mode_unavailable')) })));
    }
    return el('section', { class: 'pm-card' }, fs, st.plan ? planView() : null);
  }

  function jobSection() {
    const mode = st.box.mode;
    if (mode === 'live') return null;
    const j = C.jobFacts(st.job);
    const sec = el('section', { class: 'pm-card', 'aria-label': t('tab.posta.copy.job') }, el('h3', { text: t('tab.posta.copy.job') }));
    if (!j) {
      sec.appendChild(el('p', { class: 'pm-note', text: t(mode === 'full' ? 'tab.posta.copy.job_none_full' : 'tab.posta.copy.job_none') }));
      sec.appendChild(el('div', { class: 'pm-actions' },
        el('button', { type: 'button', class: 'btn', disabled: st.busy ? '' : null, onclick: () => act(async () => { st.estimate = await client.estimate(box.id); }), text: t('tab.posta.copy.estimate') }),
        el('button', { type: 'button', class: 'btn btn-primary', disabled: st.busy ? '' : null, onclick: () => act(async () => { await client.backfill(box.id, { start: false }); st.job = (await client.latestJob(box.id)).job; }), text: t('tab.posta.copy.create_job') })));
      if (st.estimate) sec.appendChild(el('p', { class: 'pm-note', role: 'status', text: t('tab.posta.copy.estimate_line', { n: st.estimate.messages, size: C.bigSize(st.estimate.bytes_est) }) }));
      return sec;
    }
    const why = j.reason ? ` (${t(`tab.posta.copy.reason.${C.reasonKey(j.reason)}`)})` : '';
    sec.appendChild(el('p', { class: 'pm-jobline', role: 'status', 'aria-live': 'polite' }, t(`tab.posta.copy.state.${j.state}`) + why));
    sec.appendChild(el('div', { class: 'pm-bar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(j.pct), 'aria-label': t('tab.posta.copy.progress') },
      el('div', { class: 'pm-bar-fill', style: `width:${j.pct}%` })));
    const facts = [t('tab.posta.copy.progress_text', { done: j.handled, total: j.total || '?', pct: j.pct })];
    if (j.bytes) facts.push(C.bigSize(j.bytes));
    if (j.failed) facts.push(t('tab.posta.copy.failed_n', { n: j.failed }));
    if (j.eta && j.live) facts.push(t(`tab.posta.copy.plan.eta.${j.eta.unit}`, { n: j.eta.n }));
    if (j.throttle) facts.push(t('tab.posta.copy.throttled', { rate: Math.round(j.throttle.rate) }));
    sec.appendChild(el('p', { class: 'pm-note', text: facts.join(' · ') }));
    const run = (action, params) => act(async () => { st.job = await client.jobAction(box.id, j.id, action, params); onChange(); });
    const btns = el('div', { class: 'pm-actions' });
    const add = (ok, key, fn, cls = '') => { if (ok) btns.appendChild(el('button', { type: 'button', class: 'btn ' + cls, disabled: st.busy ? '' : null, onclick: fn, text: t(`tab.posta.copy.${key}`) })); };
    add(j.canStart, 'start', () => run('start'), 'btn-primary');
    add(j.canPause, 'pause', () => run('pause'));
    add(j.canResume, 'resume', () => run('resume'), 'btn-primary');
    add(j.canRetry, 'retry', () => run('retry'));
    add(j.canCancel, 'cancel', () => run('cancel'));
    add(j.canCancel && st.box.mode === 'full', 'cancel_purge', () => { if (win.confirm(t('tab.posta.copy.cancel_purge_confirm'))) run('cancel', { purge: true }); });
    sec.appendChild(btns);
    return sec;
  }

  function limitsSection() {
    if (st.box.mode === 'live') return null;
    const f = C.limitsForm(st.box.limits);
    const inputs = {};
    const field = (k, type, extra = {}) => { inputs[k] = el('input', { class: 'input', type, id: `pm-lim-${k}`, value: f[k], ...extra }); return el('label', { class: 'pm-field', for: `pm-lim-${k}` }, el('span', { text: t(`tab.posta.copy.limit.${k}`) }), inputs[k]); };
    const form = el('form', { class: 'pm-limits', onsubmit: e => { e.preventDefault(); act(async () => {
      const lim = C.limitsPayload(Object.fromEntries(Object.entries(inputs).map(([k, n]) => [k, n.value])));
      const r = await client.settings(box.id, { limits: lim });
      st.box = { ...st.box, limits: r.settings.limits };
      if (st.job && C.watching(st.job)) st.job = await client.jobLimits(box.id, st.job.id, lim);
      st.msg = t('tab.posta.copy.saved');
    }); } },
    field('rate_per_s', 'number', { min: '1', max: '50' }), field('max_gb', 'number', { min: '0', placeholder: t('tab.posta.copy.no_limit') }),
    field('max_message_mb', 'number', { min: '1', max: '100' }), field('since', 'date'),
    el('button', { type: 'submit', class: 'btn', disabled: st.busy ? '' : null, text: t('tab.posta.copy.save_limits') }));
    return el('section', { class: 'pm-card' }, el('h3', { text: t('tab.posta.copy.limits') }), form);
  }

  function exportSection() {
    if (st.box.mode === 'live') return null;
    const sec = el('section', { class: 'pm-card' }, el('h3', { text: t('tab.posta.copy.export') }), el('p', { class: 'pm-note', text: t('tab.posta.copy.export_hint') }));
    const sel = el('select', { class: 'input', 'aria-label': t('tab.posta.copy.export_format') },
      el('option', { value: 'ndjson', text: t('tab.posta.copy.fmt.ndjson') }), st.box.mode === 'full' ? el('option', { value: 'mbox', text: t('tab.posta.copy.fmt.mbox') }) : null);
    sec.appendChild(el('div', { class: 'pm-actions' }, sel, el('button', { type: 'button', class: 'btn', disabled: st.busy ? '' : null, onclick: () => act(async () => { st.exp = await client.exportCopy(box.id, sel.value); }), text: t('tab.posta.copy.export_go') })));
    if (st.exp) sec.appendChild(el('p', { role: 'status' }, t('tab.posta.copy.export_ready', { n: st.exp.messages }) + ' ', el('a', { class: 'btn', href: exportUrl(box.id, st.exp.export_id), download: '', rel: 'noopener noreferrer', text: t('tab.posta.copy.export_download') })));
    return sec;
  }

  function deleteSection() {
    if (st.box.mode === 'live') return null;
    const label = st.box.label || st.box.address || st.box.id;
    const inp = el('input', { class: 'input', type: 'text', 'aria-label': t('tab.posta.copy.delete_type', { name: label }), placeholder: label, value: st.confirmDelete, oninput: e => { st.confirmDelete = e.target.value; } });
    return el('section', { class: 'pm-card pm-danger' }, el('h3', { text: t('tab.posta.copy.delete') }), el('p', { class: 'pm-note', text: t('tab.posta.copy.delete_hint') }), inp,
      el('button', { type: 'button', class: 'btn btn-danger', disabled: st.busy ? '' : null, onclick: () => act(async () => { await client.deleteData(box.id, st.confirmDelete); st.box = { ...st.box, mode: 'live' }; st.job = null; st.confirmDelete = ''; onChange(); }), text: t('tab.posta.copy.delete_go') }));
  }

  function draw() {
    if (destroyed) return;
    h.clear(root);
    root.appendChild(el('h2', { class: 'pm-screen-title', text: t('tab.posta.copy.title', { name: st.box.label || st.box.address || st.box.id }) }));
    if (st.loading) { root.appendChild(stateBox(h, t, 'loading')); return; }
    if (st.error) root.appendChild(stateBox(h, t, 'error', st.error));
    if (st.msg) root.appendChild(el('p', { class: 'pm-note', role: 'status', text: st.msg }));
    for (const sec of [modeSection(), jobSection(), limitsSection(), exportSection(), deleteSection()]) if (sec) root.appendChild(sec);
  }

  load();
  return { refresh: load, destroy() { destroyed = true; win.clearTimeout(timer); }, get state() { return st; } };
}
