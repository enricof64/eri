// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Settings → Connections → «Mail» (SPEC §311). Everybody's card, about THEIR OWN mailboxes.
 *
 * «Add mailbox» is a short guided flow: choose the provider → the provider's own steps (with the deep link
 * to create an app password) → address and password in masked fields → «Test connection» (a real IMAP and
 * SMTP login on the server, nothing read, nothing saved yet) → a name → done. The list shows each mailbox's
 * last test, «Test again», rename, replace password and remove. The server never returns a password and
 * this card never shows one again: editing a password means entering a new one.
 *
 * Markup is built from escaped parts only. The provider guidance (it/en, deep links) comes from
 * GET /v1/mail/providers, so adding a provider needs no change here.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, agoText } from '../ui.js';
import { t, lang as uiLang } from '../i18n.js';
import { advancedPatch, buildConfig, choosable, googleConnectBody, googleMailView, googleTwins, linkedThroughGoogle, providerFor, guide, hintText, httpFailure, ID_RX, later, missing,
  pickLang, slugify, statusOf, testOutcome } from './mail-connect-model.js';
import { PENDING_KEY } from './google-connect-model.js';

const E = escHtml;
const OPTS = { space: false };
const enc = encodeURIComponent;
const K = k => 'tab.sistema.mail.' + k;

let host = null, who = null, providers = [], instances = {}, ui = { step: 'list' }, gen = 0, google = null;

const base = () => `/v1/users/${enc(who.user_id)}/services/email`;
const L = () => pickLang(uiLang);
const prov = id => providers.find(p => p.id === id);
const gbase = () => `/v1/users/${enc(who.user_id)}/google`;

/** «Connect with Google» (SPEC §824): shares the calendar's connection and routes; Google sends the browser
 * back to the dashboard, where the Google card finishes the sign-in (one return handler, not two). */
function googleHtml() {
  const v = googleMailView(google);
  if (!v.show) return '';
  const btn = (act, key, cls, extra = '') => '<button class="btn btn-sm' + (cls ? ' ' + cls : '') + '" data-gact="' + act + '"' + extra + '>' + E(t(K(key))) + '</button>';
  const rows = v.accounts.map(a => {
    const feats = [a.calendar ? t(K('google_feat_calendar')) : t(K('google_feat_calendar_off')),
      t(K('google_feat_mail_' + a.mail))].join(' · ');
    const acts = (a.action ? btn(a.action, 'google_' + a.action, 'btn-primary', ' data-acc="' + E(a.id) + '"') : '')
      + (a.mail === 'on' ? btn('stop', 'google_stop', '', ' data-acc="' + E(a.id) + '"') : '')
      + btn('disconnect-open', 'google_disconnect', '', ' data-acc="' + E(a.id) + '" aria-expanded="false"');
    return '<div class="settings-row" style="display:block" data-gacc="' + E(a.id) + '">'
      + '<div class="settings-strong">' + E(a.email || 'Google') + '</div>'
      + '<div class="settings-note" role="status">' + E(a.needsReauth ? t(K('google_state_reauth')) : feats) + '</div>'
      + (a.mail === 'stopped' ? '<div class="settings-note">' + E(t(K('google_stopped_note'))) + '</div>' : '')
      + '<div class="set-form-row" style="flex-wrap:wrap">' + acts + '</div>'
      + '<div class="settings-note settings-warn" data-gdisc hidden role="alert">' + E(t(K('google_disconnect_note')))
      + '<div class="set-form-row">' + btn('disconnect', 'google_disconnect_yes', 'btn-danger', ' data-acc="' + E(a.id) + '"')
      + btn('disconnect-cancel', 'cancel', '', ' data-acc="' + E(a.id) + '"') + '</div></div></div>';
  }).join('');
  const connect = v.note ? '' : '<div class="set-form-row">' + btn('connect', 'google_connect', v.accounts.length ? '' : 'btn-primary') + '</div>'
    + '<p class="settings-note">' + E(t(K('google_tick_note'))) + '</p>';
  return '<div class="settings-section" data-google><div class="settings-strong">' + E(t(K('google_title'))) + '</div>'
    + '<p class="settings-note">' + E(t(K(v.note || 'google_intro'))) + '</p>' + rows + connect
    + (v.note ? '' : '<p class="settings-note">' + E(t(K('google_or'))) + '</p>') + '</div>';
}

async function googleClick(b) {
  const act = b.dataset.gact, id = b.dataset.acc || '';
  const box = b.closest('[data-gacc]');
  if (act === 'disconnect-open' || act === 'disconnect-cancel') {
    const d = box.querySelector('[data-gdisc]');
    d.hidden = act === 'disconnect-cancel';
    box.querySelector('[data-gact="disconnect-open"]').setAttribute('aria-expanded', String(!d.hidden));
    return;
  }
  b.disabled = true;
  try {
    if (act === 'connect' || act === 'allow' || act === 'allow_again' || act === 'reconnect') {
      const d = await api(gbase() + '/connect', { ...OPTS, body: googleConnectBody(act === 'connect' ? '' : id, act) });
      try { sessionStorage.setItem(PENDING_KEY, JSON.stringify({ state: d.state })); } catch { /* private window */ }
      location.href = d.url;                                  // Google's consent screen, then back to the dashboard
      return;
    }
    if (act === 'stop') {
      await api(`${gbase()}/accounts/${enc(id)}/mail`, { ...OPTS, method: 'DELETE' });
      toast(t(K('google_toast_stopped')));
    } else if (act === 'disconnect') {
      await api(`${gbase()}/accounts/${enc(id)}?mirrors=keep`, { ...OPTS, method: 'DELETE' });
      toast(t(K('google_toast_disconnected')));
    }
    await load();
  } catch (err) {
    toast(t(K('google_error'), { message: errMessage(err) }));
  } finally { if (b.isConnected) b.disabled = false; }
}

function field(id, labelKey, attrs = {}) {
  const a = Object.entries(attrs).map(([k, v]) => ` ${k}="${E(String(v))}"`).join('');
  return '<div class="svc-field"><label for="' + E(id) + '">' + E(t(labelKey)) + '</label>'
    + '<input class="search-input" id="' + E(id) + '"' + a + '></div>';
}

function steps(p) {
  return '<ol class="settings-note">' + guide(p, L()).map(parts => '<li>' + parts.map(x => x.link
    ? '<a href="' + E(x.link) + '" target="_blank" rel="noopener noreferrer">' + E(x.link) + '</a>'
    : E(x.text)).join('') + '</li>').join('') + '</ol>'
    + (p.help_url ? '<p class="settings-note"><a href="' + E(p.help_url) + '" target="_blank" rel="noopener noreferrer">'
      + E(t(K('official_help'))) + ' ↗</a></p>' : '');
}

function listHtml() {
  const ids = Object.keys(instances);
  const twins = new Set(googleTwins(instances, googleMailView(google)));
  const rows = ids.map(id => {
    const c = instances[id].config || {};
    const s = statusOf(c);
    const p = prov(c.provider);
    const hint = !s.ok && s.ok !== null ? hintText(p, s.hint, L()) || hintText(prov('generic'), s.hint, L()) : '';
    return '<div class="settings-row" style="display:block" data-mbox="' + E(id) + '">'
      + '<div class="settings-strong">' + E(c.label || id) + ' <span class="settings-dim">· ' + E(c.address || '') + '</span></div>'
      + '<div class="settings-note" role="status">' + (s.ok ? '● ' : s.ok === false ? '○ ' : '')
      + E(t(s.key)) + (s.at ? ' · ' + E(agoText(new Date(s.at * 1000).toISOString())) : '') + '</div>'
      + (hint ? '<div class="settings-note settings-warn">' + E(hint) + '</div>' : '')
      + (twins.has(id) ? '<div class="settings-note">' + E(t(K('google_twin_note'))) + '</div>' : '')
      + '<div class="set-form-row" style="flex-wrap:wrap">'
      + '<button class="btn btn-sm" data-act="retest">' + E(t(K('test_again'))) + '</button>'
      + '<button class="btn btn-sm" data-act="rename-open">' + E(t(K('rename'))) + '</button>'
      + '<button class="btn btn-sm" data-act="advanced-open">' + E(t(K('advanced'))) + '</button>'
      + '<button class="btn btn-sm" data-act="replace-open">' + E(t(K('replace_password'))) + '</button>'
      + '<button class="btn btn-sm btn-danger" data-act="remove-open">' + E(t(K('remove'))) + '</button></div>'
      + '<div data-panel hidden></div></div>';
  }).join('');
  return (rows || '<p class="settings-note">' + E(t(K('empty'))) + '</p>')
    + '<div class="set-form-row"><button class="btn btn-primary btn-sm" data-act="add">' + E(t(K('add'))) + '</button></div>'
    + (later(providers).length ? '<p class="settings-note">' + E(t(K('later'), { names: later(providers).map(p => p.name).join(', ') })) + '</p>' : '');
}

function chooseHtml() {
  return '<p class="settings-note">' + E(t(K('choose'))) + '</p><div class="set-form-row" style="flex-wrap:wrap" role="group" aria-label="'
    + E(t(K('choose'))) + '">' + choosable(providers).map(p =>
      '<button class="btn btn-sm" data-act="pick" data-prov="' + E(p.id) + '">' + E(p.id === 'generic' ? t(K('generic')) : p.name) + '</button>').join('')
    + '</div>' + '<div class="set-form-row"><button class="btn btn-sm" data-act="cancel">' + E(t(K('cancel'))) + '</button></div>';
}

function credHtml() {
  const p = prov(ui.provider);
  const f = ui.form || {};
  const g = p.id === 'generic';
  const gv = googleMailView(google);
  const prefer = p.id === 'gmail' && gv.accounts.some(a => a.mail === 'on')
    ? '<div class="settings-note settings-warn">' + E(t(K('google_prefer_note'))) + '</div>' : '';
  return '<div class="settings-strong">' + E(g ? t(K('generic')) : p.name) + '</div>' + prefer + steps(p)
    + '<div class="svc-fields">'
    + field('mc-address', K('address'), { type: 'email', autocomplete: 'off', value: f.address || '', inputmode: 'email' })
    + field('mc-password', K('password'), { type: 'password', autocomplete: 'new-password', spellcheck: 'false', autocapitalize: 'off' })
    + '<div class="settings-note">' + E(t(K('password_note'))) + '</div>'
    + (g ? field('mc-login', K('login'), { type: 'text', autocomplete: 'off', value: f.login || '' })
        + field('mc-imap_host', K('imap_host'), { type: 'text', value: f.imap_host || '' })
        + field('mc-imap_port', K('imap_port'), { type: 'number', value: f.imap_port || 993 })
        + field('mc-smtp_host', K('smtp_host'), { type: 'text', value: f.smtp_host || '' })
        + field('mc-smtp_port', K('smtp_port'), { type: 'number', value: f.smtp_port || 465 })
        + '<div class="settings-note">' + E(t(K('generic_note'))) + '</div>' : '')
    + '</div><div class="set-form-row">'
    + '<button class="btn btn-primary btn-sm" data-act="test">' + E(t(K('test'))) + '</button>'
    + '<button class="btn btn-sm" data-act="cancel">' + E(t(K('cancel'))) + '</button></div>'
    + '<div class="settings-note" role="status" aria-live="polite" data-result></div>';
}

function nameHtml() {
  const first = (ui.form.address || '').split('@')[0];
  const twin = linkedThroughGoogle(ui.form.address, googleMailView(google))
    ? '<p class="settings-note">' + E(t(K('google_twin_note'))) + '</p>' : '';
  return '<p class="settings-note" role="status">' + E(t(K('test_ok'))) + '</p>' + twin
    + '<div class="svc-fields">' + field('mc-label', K('label'), { type: 'text', maxlength: 40, value: ui.label || first }) + '</div>'
    + '<div class="settings-note">' + E(t(K('label_note'))) + '</div>'
    + '<div class="set-form-row"><button class="btn btn-primary btn-sm" data-act="save">' + E(t(K('done'))) + '</button>'
    + '<button class="btn btn-sm" data-act="cancel">' + E(t(K('cancel'))) + '</button></div>';
}

function paint() {
  if (!host) return;
  const body = ui.step === 'choose' ? chooseHtml() : ui.step === 'cred' ? credHtml() : ui.step === 'name' ? nameHtml() : listHtml();
  host.innerHTML = '<div class="settings-section"><div class="settings-title">' + E(t(K('title'))) + '</div>'
    + '<p class="settings-note">' + E(t(K('intro'))) + '</p>' + (ui.step === 'list' ? googleHtml() : '') + body + '</div>';
}

function readForm() {
  const g = id => (host.querySelector('#mc-' + id)?.value ?? '');
  return { address: g('address'), password: g('password'), login: g('login'), imap_host: g('imap_host'),
    imap_port: g('imap_port'), smtp_host: g('smtp_host'), smtp_port: g('smtp_port') };
}

function showResult(box, res, p, failKey) {
  const o = failKey ? { key: K(failKey), hint: '' } : testOutcome(res);
  const hint = failKey ? '' : (hintText(p, o.hint, L()) || hintText(prov('generic'), o.hint, L()));
  box.textContent = t(o.key) + (hint ? ' ' + hint : '');
}

async function doTest(btn) {
  const p = prov(ui.provider);
  const form = readForm();
  const box = host.querySelector('[data-result]');
  const miss = missing(p, form);
  if (miss.length) { box.textContent = t(K('fill_in')); host.querySelector('#mc-' + miss[0])?.focus(); return; }
  ui.form = { ...form, password: '' };                       // the password never stays in state
  btn.disabled = true; box.textContent = t(K('testing'));
  const me = gen;
  try {
    const res = await api(base() + '/check', { ...OPTS, body: { config: buildConfig(p, form) } });
    if (me !== gen) return;
    if (res.ok) { ui.pending = buildConfig(p, form); ui.step = 'name'; paint(); host.querySelector('#mc-label')?.focus(); return; }
    showResult(box, res, p);
  } catch (e) {
    if (me === gen) showResult(box, null, p, httpFailure(e) === 'rate_limited' ? 'rate_limited' : 'error_generic');
  } finally { btn.disabled = false; }
}

async function save() {
  const label = (host.querySelector('#mc-label')?.value || '').trim().slice(0, 40);
  if (!label) { host.querySelector('#mc-label')?.focus(); return; }
  const id = ui.replaceId || slugify(label, Object.keys(instances));
  if (!ID_RX.test(id)) return;
  const cfg = { ...ui.pending, label };
  if (!Object.keys(instances).length) cfg.default = 'true';
  try {
    await api(`${base()}/instances/${enc(id)}`, { ...OPTS, method: 'PATCH', body: { config: cfg } });
    ui = { step: 'list' };
    await load();
    try { await api(`${base()}/instances/${enc(id)}/test`, { ...OPTS, method: 'POST', body: {} }); await load(); } catch { /* status only */ }
    toast(t(K('saved'), { name: label }));
  } catch (e) { toast(t(K('save_failed'))); }
}

async function load() {
  const [cat, svcs] = await Promise.all([
    providers.length ? Promise.resolve({ providers }) : api('/v1/mail/providers', OPTS),
    api(`/v1/users/${enc(who.user_id)}/services`, OPTS)]);
  providers = cat.providers || [];
  instances = svcs.services?.email?.instances || {};
  // Google is optional here: on the LAN port `google.web_only` must never break the app-password form
  try { google = await api(gbase(), OPTS); } catch { google = null; }
  paint();
}

function panel(btn, html) {
  const box = btn.closest('[data-mbox]').querySelector('[data-panel]');
  box.hidden = false; box.innerHTML = html;
  return box;
}

async function onClick(e) {
  const g = e.target.closest('[data-gact]');
  if (g) return googleClick(g);
  const b = e.target.closest('[data-act]');
  if (!b) return;
  const act = b.dataset.act;
  const row = b.closest('[data-mbox]');
  const id = row ? row.dataset.mbox : '';
  if (act === 'add') { gen++; ui = { step: 'choose' }; paint(); return; }
  if (act === 'cancel') { gen++; ui = { step: 'list' }; paint(); return; }
  if (act === 'pick') { ui = { step: 'cred', provider: b.dataset.prov, form: {} }; paint(); host.querySelector('#mc-address')?.focus(); return; }
  if (act === 'test') return doTest(b);
  if (act === 'save') return save();
  if (act === 'retest') {
    b.disabled = true;
    try {
      const res = await api(`${base()}/instances/${enc(id)}/test`, { ...OPTS, method: 'POST', body: {} });
      toast(t(testOutcome(res).key));
    } catch (err) { toast(t(K(httpFailure(err) === 'rate_limited' ? 'rate_limited' : 'error_generic'))); }
    await load(); return;
  }
  if (act === 'rename-open') {
    panel(b, field('mc-rename', K('label'), { type: 'text', maxlength: 40, value: instances[id]?.config?.label || id })
      + '<div class="set-form-row"><button class="btn btn-primary btn-sm" data-act="rename">' + E(t('common.save')) + '</button>'
      + '<button class="btn btn-sm" data-act="panel-close">' + E(t(K('cancel'))) + '</button></div>'
      + '<div class="settings-note">' + E(t(K('rename_note'))) + '</div>');
    return;
  }
  if (act === 'rename') {
    const v = (row.querySelector('#mc-rename')?.value || '').trim().slice(0, 40);
    if (!v) return;
    try { await api(`${base()}/instances/${enc(id)}`, { ...OPTS, method: 'PATCH', body: { config: { label: v } } }); await load(); }
    catch { toast(t(K('save_failed'))); }
    return;
  }
  if (act === 'replace-open') {
    const c = instances[id]?.config || {};
    const pv = providerFor(c, providers);
    gen++; ui = { step: 'cred', provider: pv ? pv.id : 'generic', replaceId: id, label: c.label || id,
      form: { address: c.address || '', login: c.login || '', imap_host: c.imap_host || '', imap_port: c.imap_port || 993,
        smtp_host: c.smtp_host || '', smtp_port: c.smtp_port || 465 } };
    paint(); host.querySelector('#mc-password')?.focus(); return;
  }
  if (act === 'advanced-open') {
    const c = instances[id]?.config || {};
    const on = ['1', 'true', 'si', 'yes'].includes(String(c.default || '').toLowerCase());
    panel(b, '<div class="svc-fields">'
      + '<label class="set-inline-label"><input type="checkbox" id="mc-adv-default"' + (on ? ' checked' : '') + '> ' + E(t(K('adv_default'))) + '</label>'
      + '<div class="settings-note">' + E(t(K('adv_default_note'))) + '</div>'
      + field('mc-adv-display_name', K('adv_display_name'), { type: 'text', value: c.display_name || '' })
      + field('mc-adv-sent_folder', K('adv_sent_folder'), { type: 'text', value: c.sent_folder || '' })
      + '<div class="settings-note">' + E(t(K('adv_sent_note'))) + '</div>'
      + field('mc-adv-login', K('login'), { type: 'text', value: c.login || '' }) + '</div>'
      + '<div class="set-form-row"><button class="btn btn-primary btn-sm" data-act="advanced-save">' + E(t('common.save')) + '</button>'
      + '<button class="btn btn-sm" data-act="panel-close">' + E(t(K('cancel'))) + '</button></div>');
    return;
  }
  if (act === 'advanced-save') {
    const g = k => row.querySelector('#mc-adv-' + k);
    const patch = advancedPatch({ default: g('default')?.checked, display_name: g('display_name')?.value,
      sent_folder: g('sent_folder')?.value, login: g('login')?.value });
    try { await api(`${base()}/instances/${enc(id)}`, { ...OPTS, method: 'PATCH', body: { config: patch } }); toast(t(K('saved'), { name: instances[id]?.config?.label || id })); await load(); }
    catch { toast(t(K('save_failed'))); }
    return;
  }
  if (act === 'remove-open') {
    panel(b, '<div class="settings-note settings-warn" role="alert">' + E(t(K('remove_confirm'), { name: instances[id]?.config?.label || id })) + '</div>'
      + '<div class="set-form-row"><button class="btn btn-danger btn-sm" data-act="remove">' + E(t(K('remove_yes'))) + '</button>'
      + '<button class="btn btn-sm" data-act="panel-close">' + E(t(K('cancel'))) + '</button></div>');
    return;
  }
  if (act === 'remove') {
    try { await api(`${base()}/instances/${enc(id)}`, { ...OPTS, method: 'DELETE' }); toast(t(K('removed'))); await load(); }
    catch { toast(t(K('save_failed'))); }
    return;
  }
  if (act === 'panel-close') { const p = row.querySelector('[data-panel]'); p.hidden = true; p.innerHTML = ''; }
}

export async function renderMailConnect(el, me) {
  if (!el || !me || !me.user_id) return;
  host = el; who = me; ui = { step: 'list' }; gen++;
  el.innerHTML = '<div class="settings-section" style="min-height:96px" aria-busy="true"></div>';
  el.onclick = onClick;
  try { await load(); }
  catch (e) { el.innerHTML = '<div class="settings-section"><div class="settings-err">' + E(t(K('unavailable'))) + '</div></div>'; }
}
