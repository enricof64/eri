/**
 * Impostazioni → ERI proattivo (SPEC §164): what ERI may look at by itself
 * (sources), how much it may spend (LLM budget, batches), when it stays quiet,
 * the evening digest, what counts as important — and the «Cosa ha fatto ERI
 * oggi» log of every event (dropped by which rule, analysed, what it did), with
 * the proposals waiting for the person (a reply to send, a reminder to create).
 *
 * Data: GET/PUT /v1/proactive/prefs, GET /v1/proactive/events?day=,
 * POST /v1/proactive/events/{id}/accept|dismiss. The apps use the same routes.
 */
import { assist } from '../chat/client.js';
import { errMessage } from '../api.js';
import { escHtml, toast, spinner } from '../ui.js';
import { t } from '../i18n.js';
import { formFromPrefs, prefsFromForm, groupEvents, dropCounts, actionKind, hhmm,
  SOURCES, NUMBERS, LISTS, OWNER_LISTS } from './proattivo-model.js';

let day = '';

const row = (label, control, note = '') => '<div class="settings-row settings-row--center">'
  + '<span class="settings-key settings-key--auto">' + escHtml(label) + '</span>'
  + '<span class="settings-val">' + control + (note ? '<div class="settings-note">' + escHtml(note) + '</div>' : '')
  + '</span></div>';
const box = (name, on, label) => '<label class="set-inline-label"><input type="checkbox" data-pro="' + escHtml(name)
  + '"' + (on ? ' checked' : '') + '> ' + escHtml(label) + '</label>';
const input = (name, value, type = 'text', extra = '') => '<input class="search-input" type="' + escHtml(type)
  + '" data-pro="' + escHtml(name) + '" value="' + escHtml(String(value ?? '')) + '"' + extra + '>';
const area = (name, value) => '<textarea class="search-input" rows="3" data-pro="' + escHtml(name) + '">'
  + escHtml(value || '') + '</textarea>';
const card = (title, inner) => '<div class="settings-section"><div class="settings-title">' + escHtml(title)
  + '</div>' + inner + '</div>';

function settingsHtml(prefs) {
  const f = formFromPrefs(prefs);
  const owner = !!prefs.infra_owner;
  const lim = prefs.limits || {};
  let h = '<div class="settings-note">' + escHtml(t('tab.sistema.proactive.intro')) + '</div>';
  if (prefs.server_enabled === false) h += '<div class="settings-note settings-err">' + escHtml(t('tab.sistema.proactive.server_off')) + '</div>';
  h += row(t('tab.sistema.proactive.enabled'), box('enabled', f.enabled, t('tab.sistema.proactive.enabled_label')));
  h += row(t('tab.sistema.proactive.sources'), SOURCES.filter(s => s !== 'infra' || owner)
    .map(s => box('src:' + s, f.sources[s], t(`tab.sistema.proactive.source.${s}`))).join('<br>'),
  owner && f.sources.infra && !prefs.infra_active ? t('tab.sistema.proactive.infra_inactive') : t('tab.sistema.proactive.sources_note'));
  for (const k of NUMBERS) {
    const l = lim[k] || {};
    h += row(t(`tab.sistema.proactive.field.${k}`), input(k, f[k], 'number', ' min="' + escHtml(String(l.min ?? '')) + '" max="'
      + escHtml(String(l.max ?? '')) + '"'), t(`tab.sistema.proactive.help.${k}`));
  }
  h += row(t('tab.sistema.proactive.quiet'), input('quiet_start', f.quiet_start, 'time') + ' – ' + input('quiet_end', f.quiet_end, 'time'),
    t('tab.sistema.proactive.help.quiet'));
  h += row(t('tab.sistema.proactive.digest'), box('digest_enabled', f.digest_enabled, t('tab.sistema.proactive.digest_label')) + ' '
    + input('digest_time', f.digest_time, 'time'), t('tab.sistema.proactive.help.digest'));
  for (const k of LISTS) h += row(t(`tab.sistema.proactive.field.${k}`), area(k, f[k]), t(`tab.sistema.proactive.help.${k}`));
  if (owner) {
    for (const k of OWNER_LISTS) h += row(t(`tab.sistema.proactive.field.${k}`), area(k, f[k]), t(`tab.sistema.proactive.help.${k}`));
    h += row(t('tab.sistema.proactive.field.infra_agent'), input('infra_agent', f.infra_agent), t('tab.sistema.proactive.help.infra_agent'));
  }
  h += '<div class="settings-row"><button class="sb-btn primary" type="button" data-pro-save>'
    + escHtml(t('tab.sistema.proactive.save')) + '</button></div>';
  return card(t('tab.sistema.proactive.title'), h);
}

function readForm(el) {
  const f = { sources: {} };
  el.querySelectorAll('[data-pro]').forEach(x => {
    const k = x.dataset.pro;
    const v = x.type === 'checkbox' ? x.checked : x.value;
    if (k.startsWith('src:')) f.sources[k.slice(4)] = v;
    else f[k] = v;
  });
  return f;
}

function eventHtml(ev) {
  const kind = actionKind(ev);
  const a = ev.action || {};
  let extra = '';
  if (kind === 'send') {
    extra = '<textarea class="search-input" rows="4" data-pro-draft="' + escHtml(ev.id) + '">' + escHtml(a.draft || '')
      + '</textarea><button class="sb-btn primary" type="button" data-pro-accept="' + escHtml(ev.id) + '">'
      + escHtml(t('tab.sistema.proactive.act.send', { to: a.to || '' })) + '</button> ';
  } else if (kind === 'remind') {
    extra = '<button class="sb-btn primary" type="button" data-pro-accept="' + escHtml(ev.id) + '">'
      + escHtml(t('tab.sistema.proactive.act.remind', { date: a.date || '' })) + '</button> ';
  } else if (kind === 'approve_on_phone') {
    extra = '<div class="settings-note">' + escHtml(t('tab.sistema.proactive.act.fix', { verb: a.verb || '', arg: a.arg || '' })) + '</div>';
  }
  if (kind === 'send' || kind === 'remind') {
    extra += '<button class="sb-btn" type="button" data-pro-dismiss="' + escHtml(ev.id) + '">'
      + escHtml(t('tab.sistema.proactive.act.dismiss')) + '</button>';
  } else if (a.state && a.kind !== 'fix') {
    extra += '<div class="settings-note">' + escHtml(t(`tab.sistema.proactive.state.${a.state}`)) + '</div>';
  }
  const meta = [hhmm(ev.created), t(`tab.sistema.proactive.src.${ev.source}`), ev.rule, ev.count > 1 ? '×' + ev.count : '']
    .filter(Boolean).join(' · ');
  return '<div class="settings-row"><span class="settings-val"><strong>' + escHtml(ev.title) + '</strong>'
    + '<div class="settings-note">' + escHtml(meta) + '</div>'
    + (ev.outcome ? '<div>' + escHtml(ev.outcome) + '</div>' : '') + extra + '</span></div>';
}

function logHtml(data) {
  const st = data.stats || {};
  const b = st.budget || {};
  let h = '<div class="settings-row settings-row--center"><span class="settings-key settings-key--auto">'
    + escHtml(t('tab.sistema.proactive.day')) + '</span><input class="search-input" type="date" data-pro-day value="'
    + escHtml(data.day || '') + '"></div>';
  h += '<div class="settings-note">' + escHtml(t('tab.sistema.proactive.stats', { events: st.occurrences || 0, calls: st.llm_calls || 0,
    gpu: st.gpu_s_est || 0, used: b.day_used || 0, max: b.day_max || 0, pushed: st.notified || 0 })) + '</div>';
  const drops = dropCounts(data.events);
  if (drops.length) {
    h += '<div class="settings-note">' + escHtml(t('tab.sistema.proactive.dropped_line') + ' '
      + drops.slice(0, 8).map(d => d.count + ' ' + d.rule).join(', ')) + '</div>';
  }
  const groups = groupEvents(data.events).filter(g => g.group !== 'dropped');
  if (!groups.length) h += '<div class="empty">' + escHtml(t('tab.sistema.proactive.empty')) + '</div>';
  for (const g of groups) {
    h += '<div class="settings-title">' + escHtml(t(`tab.sistema.proactive.group.${g.group}`)) + ' (' + escHtml(String(g.events.length))
      + ')</div>' + g.events.map(eventHtml).join('');
  }
  return card(t('tab.sistema.proactive.log_title'), h);
}

async function renderLog(el) {
  el.innerHTML = spinner();
  let data;
  try {
    data = await assist('/v1/proactive/events' + (day ? '?day=' + encodeURIComponent(day) : ''), { space: false });
  } catch (e) {
    el.innerHTML = '<div class="empty settings-err">' + escHtml(t('tab.sistema.proactive.error', { message: errMessage(e) })) + '</div>';
    return;
  }
  el.innerHTML = logHtml(data);
  el.querySelector('[data-pro-day]')?.addEventListener('change', ev => { day = ev.target.value; renderLog(el); });
  el.querySelectorAll('[data-pro-accept]').forEach(btn => btn.addEventListener('click', async () => {
    const id = btn.dataset.proAccept;
    const draft = el.querySelector('[data-pro-draft="' + CSS.escape(id) + '"]');
    btn.disabled = true;
    try {
      const r = await assist('/v1/proactive/events/' + encodeURIComponent(id) + '/accept', { space: false,
        body: { confirm: true, ...(draft ? { draft: draft.value } : {}) } });
      toast(r.detail || t('tab.sistema.proactive.done'));
    } catch (e) { toast(errMessage(e)); }
    renderLog(el);
  }));
  el.querySelectorAll('[data-pro-dismiss]').forEach(btn => btn.addEventListener('click', async () => {
    try {
      await assist('/v1/proactive/events/' + encodeURIComponent(btn.dataset.proDismiss) + '/dismiss', { space: false, body: {} });
    } catch (e) { toast(errMessage(e)); }
    renderLog(el);
  }));
}

export async function renderProattivo(body) {
  body.innerHTML = spinner();
  let prefs;
  try {
    prefs = await assist('/v1/proactive/prefs', { space: false });
  } catch (e) {
    body.innerHTML = '<div class="empty settings-err">' + escHtml(t('tab.sistema.proactive.error', { message: errMessage(e) })) + '</div>';
    return;
  }
  body.innerHTML = '<div data-pro-settings>' + settingsHtml(prefs) + '</div><div data-pro-log></div>';
  const form = body.querySelector('[data-pro-settings]');
  form.querySelector('[data-pro-save]').addEventListener('click', async () => {
    const { body: patch, errors } = prefsFromForm(readForm(form), { owner: !!prefs.infra_owner, limits: prefs.limits });
    if (errors.length) {
      toast(t('tab.sistema.proactive.invalid', { fields: errors.map(k => t(`tab.sistema.proactive.field.${k}`)).join(', ') }));
      return;
    }
    try {
      await assist('/v1/proactive/prefs', { method: 'PUT', body: patch, space: false });
      toast(t('tab.sistema.proactive.saved'));
      renderProattivo(body);
    } catch (e) { toast(errMessage(e)); }
  });
  renderLog(body.querySelector('[data-pro-log]'));
}
