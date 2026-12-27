// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the settings controller: loads what each section needs, handles its events on its own host
 * element (so leaving the page removes every listener), and talks only to `source`. Nothing here stores mail content.
 */
import { settingsPageHtml } from './settings.js';
import { blankRule, formToRule, ruleToForm } from '../mail/rules-model.js';
import { errorKind } from './states.js';
import { createImporter } from './import-ui.js';
import { blankTemplates, createTemplates } from './templates-ui.js';
import { blankSend, createSendSettings } from './send-settings-ui.js';
import { blankMs, applyStatus, applyStart, applyPoll, applyFailure } from './microsoft-connect.js';

const cssEsc = s => (typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(s) : String(s).replace(/[^\w-]/g, '\\$&'));

export function createSettings(host, d) {
  const { source, h, win } = d;
  const st = { section: 'accounts', templates: blankTemplates(), send: blankSend(), ms: blankMs(), jobs: {}, loading: false, error: '', att: { loading: false, boxes: {}, filing: { loading: false, supported: true, error: '', rules: [], tree: [] } },
    rules: { mailbox: '', rules: [], loading: false, error: '', supported: true, previews: {}, form: null, accounts: [], hidden: false } };
  let alive = true;
  const accounts = () => d.accounts();
  const imp = createImporter({ st, source, paint: () => paint(), h, win, accounts, reloadAccounts: () => d.reloadAccounts(), hidden: () => d.hidden() });
  const tpl = createTemplates({ st, source, paint: () => paint(), confirm: m => win.confirm(m), h });
  const snd = createSendSettings({ st, source, paint: () => paint(), reloadAccounts: () => d.reloadAccounts() });
  let probed = false;
  const paint = () => {
    if (!alive) return;
    const a = host.querySelector(':focus');
    const key = a && a.dataset ? (a.dataset.mode ? `[data-mode="${a.dataset.mode}"][value="${a.value}"]` : a.dataset.pref ? `[data-pref="${a.dataset.pref}"][data-value="${a.dataset.value}"]` : a.dataset.themeSet ? `[data-theme-set="${a.dataset.themeSet}"]` : a.dataset.prefSwitch ? `[data-pref-switch="${a.dataset.prefSwitch}"]` : '') : '';
    st.rules.accounts = accounts(); st.rules.hidden = d.hidden();
    host.innerHTML = settingsPageHtml(h, { ...st, accounts: accounts(), hidden: d.hidden(), prefs: d.prefs, themeChoice: d.getTheme(), previews: st.rules.previews });
    if (key) { const again = host.querySelector(key); if (again) again.focus(); }
  };

  async function loadJobs() {
    if (!source.accountJob) return;
    await Promise.all(accounts().filter(a => a.owner_kind !== 'agent' && a.mode !== 'live').map(async a => {
      try { const j = await source.accountJob(a.id); if (j) st.jobs[a.id] = j; } catch { /* the card falls back to the list's own numbers */ }
    }));
  }

  async function loadRules() {
    const r = st.rules;
    const boxes = accounts().filter(a => a.owner_kind !== 'agent');
    if (!r.mailbox || !boxes.some(a => a.id === r.mailbox)) r.mailbox = (boxes[0] || {}).id || '';
    r.loading = true; r.error = ''; r.supported = !!source.rules; paint();
    if (!source.rules || !r.mailbox) { r.loading = false; paint(); return; }
    try { r.rules = await source.rules.list(r.mailbox); }
    catch (e) { const k = errorKind(e); if (k === 'not_found' || k === 'forbidden') r.supported = false; else r.error = k; }
    r.loading = false; paint();
  }

  async function loadAttachments() {
    const a = st.att;
    a.loading = true; paint();
    const boxes = accounts().filter(x => x.owner_kind !== 'agent' && x.mode !== 'live');
    await Promise.all(boxes.map(async b => { try { a.boxes[b.id] = await source.attText.get(b.id); } catch { a.boxes[b.id] = { state: 'off' }; } }));
    a.loading = false;
    const f = a.filing;
    f.loading = true; f.error = ''; paint();
    if (!source.filing) { f.supported = false; f.loading = false; paint(); return; }
    try { const [rules, tree] = await Promise.all([source.filing.rules(), source.filing.tree(false)]); f.rules = rules.rules || []; f.tree = tree.folders || []; f.supported = true; }
    catch (e) { const k = errorKind(e); if (k === 'not_found' || k === 'forbidden' || Number(e && e.status) === 409) f.supported = false; else f.error = k; }
    f.loading = false; paint();
  }

  // «Add Outlook.com / Microsoft 365»: the device code, polled at the interval the server gives (it answers `pending` early, never asking Microsoft too often)
  let msTimer = 0;
  const msStop = () => { if (msTimer) { win.clearTimeout(msTimer); msTimer = 0; } };
  async function loadMs() {
    if (!source.microsoft) return;
    try { applyStatus(st.ms, await source.microsoft.status()); } catch { st.ms.loaded = false; }
  }
  function msSchedule() {
    msStop();
    msTimer = win.setTimeout(async () => {
      msTimer = 0;
      if (!alive || st.ms.phase !== 'waiting') return;
      try {
        applyPoll(st.ms, await source.microsoft.poll(st.ms.flow));
        if (st.ms.phase === 'linked') { await d.reloadAccounts(); paint(); return; }
      } catch (e) { applyFailure(st.ms, e && e.code); paint(); return; }
      paint(); msSchedule();
    }, st.ms.interval * 1000);
  }
  async function msStart() {
    msStop();
    try { applyStart(st.ms, await source.microsoft.start()); paint(); msSchedule(); }
    catch (e) { applyFailure(st.ms, e && e.code); paint(); }
  }

  async function show(section) {
    st.section = section; st.error = '';
    if (!probed && source.importer) { probed = true; imp.probe().then(() => paint()); }
    if (section !== 'templates' && source.templates && !st.templates.enabled) tpl.load().then(() => paint());          // the nav entry shows only when the server has templates on
    if (section === 'accounts') { st.loading = true; paint(); try { await d.reloadAccounts(); await loadJobs(); await loadMs(); } catch (e) { st.error = errorKind(e); } st.loading = false; paint(); }
    else if (section === 'rules') await loadRules();
    else if (section === 'import') await imp.load();
    else if (section === 'attachments') await loadAttachments();
    else if (section === 'signatures') { st.send = blankSend(); st.loading = true; paint(); try { await d.reloadAccounts(); } catch (e) { st.error = errorKind(e); } st.loading = false; paint(); }
    else if (section === 'templates') { st.templates.loading = true; paint(); await tpl.load(); st.templates.loading = false; paint(); }
    else paint();
  }

  const guard = async fn => { try { await fn(); } catch (e) { d.toast(h.t(errorKind(e) === 'forbidden' ? 'mail.app.err.forbidden.body' : 'mail.app.act_failed')); } };

  function readForm(form) {
    const f = st.rules.form;
    const g = (n, i) => form.querySelector(`[data-f="${n}"]${i === undefined ? '' : `[data-i="${i}"]`}`);
    f.name = g('name').value; f.join = g('join', 0).value; f.stop = g('stop').checked;
    f.conditions = f.conditions.map((c, i) => ({ ...c, field: g('cfield', i).value, op: g('cop', i).value, value: g('cvalue', i).value }));
    f.then = f.then.map((a, i) => ({ ...a, action: g('aaction', i).value, target: g('atarget', i) ? g('atarget', i).value : '' }));
  }

  host.addEventListener('click', e => {
    const el = e.target.closest('button, a, input');
    if (!el) return;
    if (imp.click(el)) return;
    if (tpl.click(el)) return;
    if (el.dataset.ms) { if (el.dataset.ms === 'start') msStart(); else { msStop(); st.ms.phase = 'idle'; st.ms.flow = ''; st.ms.user_code = ''; paint(); } return; }
    if (el.dataset.fileDelete) {
      const a = accounts().find(x => x.id === el.dataset.fileDelete);
      if (a && win.confirm(h.t('mail.app.set.file_delete_confirm', { name: a.label }))) guard(async () => { await source.deleteArchive(a.id, a.label); await d.reloadAccounts(); paint(); });
      return;
    }
    if (el.dataset.job) { guard(async () => { await source.jobAction(el.dataset.mailbox, el.dataset.jid, el.dataset.job); await loadJobs(); paint(); }); return; }
    if (el.dataset.pref) { d.setPref(el.dataset.pref, el.dataset.value); paint(); return; }
    if (el.dataset.themeSet) { d.setTheme(el.dataset.themeSet); paint(); return; }
    if (el.dataset.att) { const m = el.dataset.mailbox; guard(async () => { const r = await source.attText[el.dataset.att](m); st.att.boxes[m] = r.state || r; paint(); }); return; }
    if (el.dataset.filingRuleDel) { guard(async () => { await source.filing.deleteRule(el.dataset.filingRuleDel); st.att.filing.rules = st.att.filing.rules.filter(r => r.id !== el.dataset.filingRuleDel); paint(); }); return; }
    if (el.matches('[data-filing-refresh]')) { guard(async () => { st.att.filing.tree = (await source.filing.tree(true)).folders || []; paint(); }); return; }
    const k = el.dataset.rule;
    if (!k) return;
    const r = st.rules;
    const form = host.querySelector('[data-rule-form]');
    if (form && ['cond-add', 'cond-del', 'act-add', 'act-del'].includes(k)) readForm(form);
    if (k === 'new') { r.form = blankRule(); paint(); }
    else if (k === 'cancel') { r.form = null; paint(); }
    else if (k === 'cond-add') { r.form.conditions.push({ field: 'sender_domain', op: 'is', value: '' }); paint(); }
    else if (k === 'cond-del') { r.form.conditions.splice(Number(el.dataset.i), 1); paint(); }
    else if (k === 'act-add') { r.form.then.push({ action: 'archive', target: '' }); paint(); }
    else if (k === 'act-del') { r.form.then.splice(Number(el.dataset.i), 1); paint(); }
    else if (k === 'edit') { const rule = r.rules.find(x => x.id === el.dataset.rid); const f = rule && ruleToForm(rule); if (f) { r.form = { ...f, id: rule.id }; paint(); } else d.toast(h.t('mail.app.rule.nested')); }
    else if (k === 'delete') { if (win.confirm(h.t('mail.app.rule.delete_confirm'))) guard(async () => { await source.rules.remove(r.mailbox, el.dataset.rid); await loadRules(); }); }
    else if (k === 'preview') guard(async () => { r.previews[el.dataset.rid] = await source.rules.action(r.mailbox, el.dataset.rid, 'preview'); const rule = r.rules.find(x => x.id === el.dataset.rid); if (rule) rule.previewed = true; paint(); });
    else if (k === 'enable' || k === 'disable') {
      if (el.getAttribute('aria-disabled') === 'true') { d.toast(h.t('mail.app.rule.preview_first')); return; }
      guard(async () => { await source.rules.action(r.mailbox, el.dataset.rid, k); await loadRules(); });
    }
  });

  host.addEventListener('change', e => {
    const t = e.target;
    if (imp.change(t)) return;
    if (t.dataset.mode) { guard(async () => { await source.setMode(t.dataset.mode, t.value); d.toast(h.t('mail.app.set.mode_saved')); await d.reloadAccounts(); await loadJobs(); paint(); }).then(paint); return; }
    if (t.dataset.attSwitch) {
      const m = t.dataset.attSwitch, ex = host.querySelector(`[data-att-existing="${cssEsc(m)}"]`);
      if (!t.checked && !win.confirm(h.t('mail.app.att.off_confirm'))) { t.checked = true; return; }
      guard(async () => { st.att.boxes[m] = await source.attText.set(m, t.checked, !!(ex && ex.checked)); }).then(paint); return;
    }
    if (t.dataset.hint !== undefined || t.dataset.hintOff !== undefined || t.dataset.hintSens !== undefined) {
      const id = t.dataset.hint ?? t.dataset.hintOff ?? t.dataset.hintSens;
      const row = host.querySelector(`[data-hint-row="${cssEsc(id)}"]`);
      const body = { text: row.querySelector('[data-hint]').value, off: row.querySelector('[data-hint-off]').checked, sensitive_ok: row.querySelector('[data-hint-sens]').checked };
      guard(async () => { await source.filing.setHint(id, body); const f = st.att.filing.tree.find(x => x.id === id); if (f) f.hint = body; d.toast(h.t('mail.app.file.set.saved')); }); return;
    }
    if (t.dataset.prefSwitch) { d.setPref(t.dataset.prefSwitch, t.checked); paint(); return; }
    if (t.matches('[data-rules-account]')) { st.rules.mailbox = t.value; st.rules.form = null; st.rules.previews = {}; loadRules(); }
  });

  host.addEventListener('submit', e => {
    if (e.target.matches('[data-send-form]')) { e.preventDefault(); snd.submit(e.target); return; }
    if (e.target.matches('[data-tpl-form]')) { e.preventDefault(); tpl.submit(e.target); return; }
    if (!e.target.matches('[data-rule-form]')) return;
    e.preventDefault();
    readForm(e.target);
    const f = st.rules.form;
    const body = formToRule(f);
    if (!body.name || !body.then.length) { d.toast(h.t('mail.app.rule.incomplete')); return; }
    guard(async () => { await source.rules.save(st.rules.mailbox, body, f.id || ''); st.rules.form = null; d.toast(h.t('mail.app.rule.saved')); await loadRules(); });
  });

  return { show, repaint: paint, destroy() { alive = false; msStop(); imp.destroy(); host.innerHTML = ''; }, state: st };
}
