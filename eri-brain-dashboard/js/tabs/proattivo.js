// SPDX-License-Identifier: MPL-2.0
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
import { renderCard as renderWebPush } from '../webpush.js';
import { formFromPrefs, prefsFromForm, groupEvents, dropCounts, actionKind, hhmm, canFeedback, canResumeChat, chatHref, shadowSummary,
  FLAGS, SHADOW,
  SOURCES, NUMBERS, LISTS, OWNER_LISTS, contextForm, contextFromForm, PLACE_KINDS,
  LEAVE_MODES } from './proattivo-model.js';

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
  h += row(t('tab.sistema.proactive.funnel'), FLAGS.map(k => box(k, f[k], t(`tab.sistema.proactive.flag.${k}`))).join('<br>'),
    t('tab.sistema.proactive.help.funnel'));
  h += row(t('tab.sistema.proactive.shadow'), SHADOW.map(k => box('shadow:' + k, f.shadow[k], t(`tab.sistema.proactive.source.${k}`))).join('<br>'),
    t('tab.sistema.proactive.help.shadow'));
  if (owner) {
    h += row(t('tab.sistema.proactive.field.infra_daily_dedup'), box('infra_daily_dedup', f.infra_daily_dedup,
      t('tab.sistema.proactive.flag.infra_daily_dedup')), t('tab.sistema.proactive.help.infra_daily_dedup'));
    for (const k of OWNER_LISTS) h += row(t(`tab.sistema.proactive.field.${k}`), area(k, f[k]), t(`tab.sistema.proactive.help.${k}`));
    h += row(t('tab.sistema.proactive.field.infra_agent'), input('infra_agent', f.infra_agent), t('tab.sistema.proactive.help.infra_agent'));
  }
  h += '<div class="settings-row"><button class="sb-btn primary" type="button" data-pro-save>'
    + escHtml(t('tab.sistema.proactive.save')) + '</button></div>';
  return card(t('tab.sistema.proactive.title'), h);
}

// ── «Luoghi e tempi» (SPEC §176) ─────────────────────────────────────────────

const select = (name, value, options, labelOf) => '<select class="search-input" data-ctx="' + escHtml(name) + '">'
  + options.map(o => '<option value="' + escHtml(o) + '"' + (o === value ? ' selected' : '') + '>'
    + escHtml(labelOf(o)) + '</option>').join('') + '</select>';

function placeRow(p, i) {
  const k = 'place:' + i + ':';
  return '<div class="settings-row" data-ctx-place="' + i + '"><span class="settings-val">'
    + '<input class="search-input" data-ctx="' + k + 'name" placeholder="' + escHtml(t('tab.sistema.context.place_name'))
    + '" value="' + escHtml(p.name || '') + '"> '
    + '<select class="search-input" data-ctx="' + k + 'kind">' + PLACE_KINDS.map(o => '<option value="' + o + '"'
      + (o === p.kind ? ' selected' : '') + '>' + escHtml(t(`tab.sistema.context.kind.${o}`)) + '</option>').join('') + '</select> '
    + '<input class="search-input" data-ctx="' + k + 'address" placeholder="' + escHtml(t('tab.sistema.context.place_address'))
    + '" value="' + escHtml(p.address || '') + '"> '
    + '<input class="search-input" type="number" min="50" max="1000" data-ctx="' + k + 'radius_m" placeholder="m" value="'
    + escHtml(String(p.radius_m ?? '')) + '"> '
    + '<input type="hidden" data-ctx="' + k + 'id" value="' + escHtml(p.id || '') + '">'
    + '<button class="sb-btn" type="button" data-ctx-remove="' + i + '">' + escHtml(t('tab.sistema.context.remove')) + '</button>'
    + '</span></div>';
}

function contextHtml(ctx, form) {
  const f = form || contextForm(ctx);
  const today = ctx.today || {};
  let h = '<div class="settings-note">' + escHtml(t('tab.sistema.context.intro')) + '</div>';
  if (!ctx.router_configured) h += '<div class="settings-note settings-err">' + escHtml(t('tab.sistema.context.no_router')) + '</div>';
  if (!ctx.home_configured) h += '<div class="settings-note settings-err">' + escHtml(t('tab.sistema.context.no_home')) + '</div>';
  const cbox = (k) => '<label class="set-inline-label"><input type="checkbox" data-ctx="' + k + '"' + (f[k] ? ' checked' : '')
    + '> ' + escHtml(t(`tab.sistema.context.field.${k}`)) + '</label>';
  h += row(t('tab.sistema.context.leave'), cbox('leave_alerts') + '<br>'
    + escHtml(t('tab.sistema.context.margin')) + ' ' + '<input class="search-input" type="number" min="0" max="60" data-ctx="leave_margin_min" value="'
    + escHtml(String(f.leave_margin_min)) + '"> ' + select('leave_mode', f.leave_mode, LEAVE_MODES, o => t(`tab.sistema.context.mode.${o}`)),
  t('tab.sistema.context.help.leave'));
  h += row(t('tab.sistema.context.places_triggers'), ['place_triggers', 'shop_reminders', 'home_summary', 'announce_return']
    .map(cbox).join('<br>'), t('tab.sistema.context.help.places'));
  h += row(t('tab.sistema.context.phrasing'), cbox('llm_phrasing'), t('tab.sistema.context.help.phrasing'));
  h += '<div class="settings-title">' + escHtml(t('tab.sistema.context.places')) + '</div>'
    + '<div class="settings-note">' + escHtml(t('tab.sistema.context.help.places_list')) + '</div>'
    + '<div data-ctx-places>' + f.places.map(placeRow).join('') + '</div>'
    + '<div class="settings-row"><button class="sb-btn" type="button" data-ctx-add>' + escHtml(t('tab.sistema.context.add')) + '</button></div>';
  h += '<div class="settings-note">' + escHtml(t('tab.sistema.context.today', { fences: today.fence_events || 0,
    router: today.router_calls || 0, llm: today.llm_calls || 0, pushes: today.pushes || 0 })) + '</div>';
  h += '<div class="settings-row"><button class="sb-btn primary" type="button" data-ctx-save>'
    + escHtml(t('tab.sistema.proactive.save')) + '</button></div>';
  return card(t('tab.sistema.context.title'), h);
}

function readContext(el) {
  const f = { places: [] };
  el.querySelectorAll('[data-ctx]').forEach(x => {
    const k = x.dataset.ctx;
    const v = x.type === 'checkbox' ? x.checked : x.value;
    const m = k.match(/^place:(\d+):(\w+)$/);
    if (m) (f.places[+m[1]] ||= {})[m[2]] = v;
    else f[k] = v;
  });
  f.places = f.places.filter(Boolean);
  return f;
}

function mountContext(el, ctx, form) {
  el.innerHTML = contextHtml(ctx, form);
  el.querySelector('[data-ctx-add]').addEventListener('click', () => {
    const f = readContext(el);
    f.places.push({ name: '', kind: 'shop', address: '' });
    mountContext(el, ctx, f);
  });
  el.querySelectorAll('[data-ctx-remove]').forEach(b => b.addEventListener('click', () => {
    const f = readContext(el);
    f.places.splice(+b.dataset.ctxRemove, 1);
    mountContext(el, ctx, f);
  }));
  el.querySelector('[data-ctx-save]').addEventListener('click', async () => {
    const { body, errors } = contextFromForm(readContext(el), { limits: ctx.limits, original: ctx.places });
    if (errors.length) {
      toast(t('tab.sistema.proactive.invalid', { fields: errors.map(k => k.startsWith('place:')
        ? t('tab.sistema.context.place_n', { n: k.slice(6) }) : t(`tab.sistema.context.field.${k}`)).join(', ') }));
      return;
    }
    try {
      const next = await assist('/v1/proactive/context', { method: 'PUT', body, space: false });
      toast(t('tab.sistema.proactive.saved'));
      mountContext(el, next);
    } catch (e) { toast(errMessage(e)); }
  });
}

async function renderContext(el) {
  let ctx;
  try {
    ctx = await assist('/v1/proactive/context', { space: false });
  } catch (e) {
    el.innerHTML = '<div class="empty settings-err">' + escHtml(t('tab.sistema.proactive.error', { message: errMessage(e) })) + '</div>';
    return;
  }
  mountContext(el, ctx);
}

function readForm(el) {
  const f = { sources: {} };
  el.querySelectorAll('[data-pro]').forEach(x => {
    const k = x.dataset.pro;
    const v = x.type === 'checkbox' ? x.checked : x.value;
    if (k.startsWith('src:')) f.sources[k.slice(4)] = v;
    else if (k.startsWith('shadow:')) (f.shadow ||= {})[k.slice(7)] = v;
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
  if (canResumeChat(ev)) {
    extra += '<button class="sb-btn primary" type="button" data-pro-chat="' + escHtml(ev.id) + '">'
      + escHtml(t('tab.sistema.proactive.act.chat')) + '</button> ';
  }
  if (ev.why_text) extra += '<div class="settings-note" data-pro-why>' + escHtml(t('tab.sistema.proactive.why') + ' ' + ev.why_text) + '</div>';
  if (canFeedback(ev)) {
    extra += ['not_urgent', 'was_urgent'].map(v => '<button class="sb-btn' + (ev.feedback === v ? ' primary' : '')
      + '" type="button" data-pro-fb="' + escHtml(ev.id) + ':' + v + '">' + escHtml(t(`tab.sistema.proactive.fb.${v}`)) + '</button>').join(' ');
  }
  const meta = [hhmm(ev.created), t(`tab.sistema.proactive.src.${ev.source}`), ev.rule, ev.count > 1 ? '×' + ev.count : '']
    .filter(Boolean).join(' · ');
  return '<div class="settings-row"><span class="settings-val"><strong>' + escHtml(ev.title) + '</strong>'
    + '<div class="settings-note">' + escHtml(meta) + '</div>'
    + (ev.outcome ? '<div>' + escHtml(ev.outcome) + '</div>' : '') + extra + '</span></div>';
}

function suggestionsHtml(list) {
  if (!list || !list.length) return '';
  return card(t('tab.sistema.proactive.sugg.title'), '<div class="settings-note">' + escHtml(t('tab.sistema.proactive.sugg.note')) + '</div>'
    + list.map(s => '<div class="settings-row"><span class="settings-val">'
      + escHtml(t(`tab.sistema.proactive.sugg.${s.kind}`, { sender: s.sender, n: s.count })) + ' '
      + '<button class="sb-btn primary" type="button" data-pro-sugg-accept="' + escHtml(s.id) + '">' + escHtml(t('tab.sistema.proactive.sugg.accept')) + '</button> '
      + '<button class="sb-btn" type="button" data-pro-sugg-dismiss="' + escHtml(s.id) + '">' + escHtml(t('tab.sistema.proactive.sugg.dismiss')) + '</button>'
      + '</span></div>').join(''));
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
  const sh = shadowSummary(data.shadow);
  if (sh) h += '<div class="settings-note">' + escHtml(t('tab.sistema.proactive.shadow_line', { n: sh.total, days: sh.days, target: sh.target })) + '</div>';
  const groups = groupEvents(data.events).filter(g => g.group !== 'dropped');
  if (!groups.length) h += '<div class="empty">' + escHtml(t('tab.sistema.proactive.empty')) + '</div>';
  for (const g of groups) {
    h += '<div class="settings-title">' + escHtml(t(`tab.sistema.proactive.group.${g.group}`)) + ' (' + escHtml(String(g.events.length))
      + ')</div>' + g.events.map(eventHtml).join('');
  }
  return suggestionsHtml(data.suggestions) + card(t('tab.sistema.proactive.log_title'), h);
}

async function renderLog(el) {
  el.innerHTML = spinner();
  let data;
  try {
    data = await assist('/v1/proactive/events?shadow=true' + (day ? '&day=' + encodeURIComponent(day) : ''), { space: false });
    data.shadow = await assist('/v1/proactive/shadow', { space: false }).catch(() => null);
    data.suggestions = (await assist('/v1/proactive/suggestions', { space: false }).catch(() => ({}))).suggestions || [];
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
  el.querySelectorAll('[data-pro-chat]').forEach(btn => btn.addEventListener('click', async () => {
    btn.disabled = true;
    // The tab is opened inside the click (after an await the browser would block it) and pointed at the chat once the server answers.
    const win = window.open('about:blank', '_blank');
    try {
      const r = await assist('/v1/proactive/events/' + encodeURIComponent(btn.dataset.proChat) + '/chat', { space: false, body: {} });
      const href = chatHref(r);
      if (!href) throw new Error(t('tab.sistema.proactive.act.chat_failed'));
      if (win) win.location.href = href; else window.location.assign(href);
    } catch (e) {
      if (win) win.close();
      toast(errMessage(e));
    }
    btn.disabled = false;
  }));
  el.querySelectorAll('[data-pro-fb]').forEach(btn => btn.addEventListener('click', async () => {
    const [id, value] = btn.dataset.proFb.split(':');
    const ev = (data.events || []).find(e => e.id === id);
    try {
      await assist('/v1/proactive/events/' + encodeURIComponent(id) + '/feedback', { space: false,
        body: { value: ev && ev.feedback === value ? 'clear' : value } });
      toast(t('tab.sistema.proactive.fb.saved'));
    } catch (e) { toast(errMessage(e)); }
    renderLog(el);
  }));
  el.querySelectorAll('[data-pro-sugg-accept]').forEach(btn => btn.addEventListener('click', async () => {
    try {
      await assist('/v1/proactive/suggestions/' + encodeURIComponent(btn.dataset.proSuggAccept) + '/accept', { space: false, body: { confirm: true } });
      toast(t('tab.sistema.proactive.sugg.applied'));
    } catch (e) { toast(errMessage(e)); }
    renderLog(el);
  }));
  el.querySelectorAll('[data-pro-sugg-dismiss]').forEach(btn => btn.addEventListener('click', async () => {
    try {
      await assist('/v1/proactive/suggestions/' + encodeURIComponent(btn.dataset.proSuggDismiss) + '/dismiss', { space: false, body: {} });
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
  body.innerHTML = '<div class="settings-section" data-pro-webpush></div><div data-notify-prefs></div><div data-pro-settings>' + settingsHtml(prefs)
    + '</div><div data-pro-context></div><div data-pro-log></div>';
  renderWebPush(body.querySelector('[data-pro-webpush]'));      // SPEC §434: this browser's notifications
  // which channel carries each kind of notification, and the morning briefing (drawn on its own)
  import('../settings/notify-prefs.js').then(m => m.mountNotifyPrefs(body.querySelector('[data-notify-prefs]'))).catch(() => {});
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
  renderContext(body.querySelector('[data-pro-context]'));
  renderLog(body.querySelector('[data-pro-log]'));
}
