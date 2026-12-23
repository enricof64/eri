// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the settings controller: loads what each section needs, handles its events on its own host
 * element (so leaving the page removes every listener), and talks only to `source`. Nothing here stores mail content.
 */
import { settingsPageHtml } from './settings.js';
import { blankRule, formToRule, ruleToForm } from '../mail/rules-model.js';
import { errorKind } from './states.js';
import { createImporter } from './import-ui.js';

export function createSettings(host, d) {
  const { source, h, win } = d;
  const st = { section: 'accounts', jobs: {}, loading: false, error: '',
    rules: { mailbox: '', rules: [], loading: false, error: '', supported: true, previews: {}, form: null, accounts: [], hidden: false } };
  let alive = true;
  const accounts = () => d.accounts();
  const imp = createImporter({ st, source, paint: () => paint(), h, win, accounts, reloadAccounts: () => d.reloadAccounts(), hidden: () => d.hidden() });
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

  async function show(section) {
    st.section = section; st.error = '';
    if (!probed && source.importer) { probed = true; imp.probe().then(() => paint()); }
    if (section === 'accounts') { st.loading = true; paint(); try { await d.reloadAccounts(); await loadJobs(); } catch (e) { st.error = errorKind(e); } st.loading = false; paint(); }
    else if (section === 'rules') await loadRules();
    else if (section === 'import') await imp.load();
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
    if (el.dataset.fileDelete) {
      const a = accounts().find(x => x.id === el.dataset.fileDelete);
      if (a && win.confirm(h.t('mail.app.set.file_delete_confirm', { name: a.label }))) guard(async () => { await source.deleteArchive(a.id, a.label); await d.reloadAccounts(); paint(); });
      return;
    }
    if (el.dataset.job) { guard(async () => { await source.jobAction(el.dataset.mailbox, el.dataset.jid, el.dataset.job); await loadJobs(); paint(); }); return; }
    if (el.dataset.pref) { d.setPref(el.dataset.pref, el.dataset.value); paint(); return; }
    if (el.dataset.themeSet) { d.setTheme(el.dataset.themeSet); paint(); return; }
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
    if (t.dataset.prefSwitch) { d.setPref(t.dataset.prefSwitch, t.checked); paint(); return; }
    if (t.matches('[data-rules-account]')) { st.rules.mailbox = t.value; st.rules.form = null; st.rules.previews = {}; loadRules(); }
  });

  host.addEventListener('submit', e => {
    if (!e.target.matches('[data-rule-form]')) return;
    e.preventDefault();
    readForm(e.target);
    const f = st.rules.form;
    const body = formToRule(f);
    if (!body.name || !body.then.length) { d.toast(h.t('mail.app.rule.incomplete')); return; }
    guard(async () => { await source.rules.save(st.rules.mailbox, body, f.id || ''); st.rules.form = null; d.toast(h.t('mail.app.rule.saved')); await loadRules(); });
  });

  return { show, repaint: paint, destroy() { alive = false; imp.destroy(); host.innerHTML = ''; }, state: st };
}
