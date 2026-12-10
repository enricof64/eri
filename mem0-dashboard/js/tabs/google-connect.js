// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → I miei collegamenti → «Google» (SPEC §310). For every person, about THEIR OWN accounts.
 *
 * «Connect Google account» sends the browser to Google's consent screen; Google sends it back to the
 * dashboard with `?code=&state=gg1.…`. The boot (google-return.js) moves that into sessionStorage, cleans
 * the address bar and opens this section, and this card finishes it with the person's own session. For
 * each linked account the person picks which calendars to mirror into their own Nextcloud as
 * «Google – <name>» (read-only by default), sees when each last ran and what went wrong in plain words, can
 * sync now, reconnect, or disconnect (keeping or removing the mirrored calendars). «Allow changes from
 * ERI» asks Google for the full calendar permission (incremental consent); only then can a calendar be set
 * to Two-way, which always starts as a preview («would create 3, update 2, delete 0») with an Apply
 * button, and a sync that would delete too much waits for the person. No token ever reaches the browser.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, agoText } from '../ui.js';
import { t } from '../i18n.js';
import { PENDING_KEY, RETURN_KEY, accountState, bareName, calendarStatus, canChoose, choicesBody, conflictCounts, conflictSlug,
  pairView, selectedMode, twowayStatus } from './google-connect-model.js';
import { driveBlockHtml, mountDrive } from './google-drive.js';

const enc = encodeURIComponent;
const base = who => `/v1/users/${enc(who.user_id)}/google`;
const OPTS = { space: false };

function take(key) {
  try {
    const v = sessionStorage.getItem(key);
    sessionStorage.removeItem(key);
    return v ? JSON.parse(v) : null;
  } catch { return null; }
}

/** Finish what Google sent back. A return whose state this tab did not start is refused. */
async function finishReturn(who) {
  const ret = take(RETURN_KEY);
  if (!ret) return;
  const mine = take(PENDING_KEY);
  if (!mine || mine.state !== ret.state) { toast(t('tab.sistema.google.bad_return')); return; }
  try {
    const body = ret.kind === 'callback' ? { code: ret.code, state: ret.state } : { error: ret.error, state: ret.state };
    await api(`${base(who)}/callback`, { ...OPTS, body });
    toast(t('tab.sistema.google.connected'));
  } catch (err) {
    toast(t('tab.sistema.google.error', { message: errMessage(err) }));
  }
}

/** Markup is built with string concatenation of escaped parts (never an interpolated raw fragment). */
const E = escHtml;

function twowayCell(acc, c) {
  if (!c.selected) return '';
  const v = pairView(acc, c);
  const id = 'gmode-' + acc.id + '-' + c.id;
  const ok = canChoose(acc, c);
  const mode = selectedMode(c);
  let h = '<div class="set-form-row" style="flex-basis:100%;flex-wrap:wrap;align-items:center;margin:0">'
    + '<label for="' + E(id) + '" class="settings-note" style="margin:0">' + E(t('tab.sistema.google.mode_label')) + '</label>'
    + '<select class="input" id="' + E(id) + '" data-mode="' + E(c.id) + '"' + (ok || mode === 'twoway' ? '' : ' disabled') + '>'
    + '<option value="readonly"' + (mode === 'readonly' ? ' selected' : '') + '>' + E(t('tab.sistema.google.mode_readonly')) + '</option>'
    + '<option value="twoway"' + (mode === 'twoway' ? ' selected' : '') + (ok ? '' : ' disabled') + '>' + E(t('tab.sistema.google.mode_twoway')) + '</option>'
    + '</select><span class="badge">' + E(t(v.stateKey)) + '</span></div>';
  const notes = [];
  if (v.pair === 'paused' && v.pausedKey) notes.push(t(v.pausedKey));
  if (v.showPlan) {
    notes.push(t('tab.sistema.google.plan_google', { c: v.plan.cg, u: v.plan.ug, d: v.plan.dg }));
    notes.push(t('tab.sistema.google.plan_nextcloud', { c: v.plan.cn, u: v.plan.un, d: v.plan.dn }));
    notes.push(t('tab.sistema.google.plan_hint'));
  }
  if (v.pair === 'needs_review') notes.push(t('tab.sistema.google.review_note', { d: v.plan.dg + v.plan.dn }));
  if (v.notEditable) notes.push(t('tab.sistema.google.not_editable_note', { n: v.notEditable }));
  if (v.pending) notes.push(t('tab.sistema.google.pending_note', { n: v.pending }));
  if (v.conflicts) notes.push(t('tab.sistema.google.conflicts_note', { n: v.conflicts }));
  if (notes.length) h += '<div class="settings-note" role="status" style="flex-basis:100%;margin:0">' + E(notes.join(' · ')) + '</div>';
  const acts = [];
  if (v.canApply) acts.push('<button class="btn btn-sm btn-primary" data-act="apply" data-cal="' + E(c.id) + '">' + E(t(v.applyKey)) + '</button>');
  if (v.conflicts) acts.push('<button class="btn btn-sm" data-act="conflicts" data-cal="' + E(c.id) + '" aria-expanded="false">' + E(t('tab.sistema.google.show_conflicts')) + '</button>');
  if (acts.length) h += '<div class="set-form-row" style="flex-basis:100%;margin:0">' + acts.join('') + '</div>';
  return h + '<div class="settings-note" data-conflicts="' + E(c.id) + '" hidden style="flex-basis:100%;margin:0"></div>';
}

function calRow(acc, c) {
  const st = calendarStatus(c);
  const bits = [t(st.key)];
  if (st.when) bits.push(agoText(st.when));
  if (c.selected && c.last_sync) bits.push(t('tab.sistema.google.events', { n: c.event_count }));
  const id = 'gcal-' + acc.id + '-' + c.id;
  const label = c.summary || c.id;
  return '<div class="set-form-row" data-cal-row="' + E(c.id) + '" style="flex-wrap:wrap;align-items:center">'
    + '<label for="' + E(id) + '" style="display:flex;gap:8px;align-items:center">'
    + '<input type="checkbox" id="' + E(id) + '" data-cal="' + E(c.id) + '"' + (c.selected ? ' checked' : '') + '>'
    + '<span>' + E(label) + (c.primary ? ' <span class="badge">' + E(t('tab.sistema.google.primary')) + '</span>' : '') + '</span></label>'
    + '<span class="settings-note" style="margin:0">' + E(t('tab.sistema.google.prefix')) + '</span>'
    + '<input type="text" class="input" maxlength="80" data-name="' + E(c.id) + '" value="' + E(bareName(c)) + '"'
    + ' aria-label="' + E(t('tab.sistema.google.name_label', { name: label })) + '"' + (c.selected ? '' : ' disabled') + '>'
    + '<div class="settings-note" role="status" style="flex-basis:100%;margin:0">' + E(bits.join(' · ')) + '</div>'
    + twowayCell(acc, c) + '</div>';
}

/** «Allow changes from ERI» / «Stop allowing changes», with what the person is about to see at Google. */
function changesBlock(acc) {
  const st = twowayStatus(acc);
  if (st === 'global_off') return '<div class="settings-note">' + E(t('tab.sistema.google.changes_global_off')) + '</div>';
  const allowed = st === 'allowed';
  return '<div class="settings-note" data-changes role="status">'
    + '<strong>' + E(t('tab.sistema.google.changes_title')) + '</strong> '
    + E(t(allowed ? 'tab.sistema.google.changes_on' : st === 'missing' ? 'tab.sistema.google.changes_missing' : 'tab.sistema.google.changes_off'))
    + '</div><div class="set-form-row">'
    + (allowed ? btn('stop', 'tab.sistema.google.changes_stop') : btn('allow', 'tab.sistema.google.changes_allow'))
    + '</div>';
}

function btn(act, key, cls) {
  return '<button class="btn btn-sm' + (cls ? ' ' + cls : '') + '" data-act="' + act + '">' + E(t(key)) + '</button>';
}

function accountBlock(acc) {
  const s = accountState(acc);
  const cals = (acc.calendars || []).map(c => calRow(acc, c)).join('')
    || '<div class="settings-note">' + E(t('tab.sistema.google.no_calendars')) + '</div>';
  const a = acc.id;
  const actions = acc.needs_reauth
    ? btn('reconnect', 'tab.sistema.google.reconnect', 'btn-primary')
    : btn('save', 'tab.sistema.google.save', 'btn-primary') + btn('sync', 'tab.sistema.google.sync_now')
      + btn('reload', 'tab.sistema.google.reload');
  return '<div class="settings-row" style="display:block" data-acc="' + E(a) + '">'
    + '<div class="settings-strong">' + E(acc.email || t('tab.sistema.google.account'))
    + (s.attention ? ' <span class="badge">' + E(t('tab.sistema.google.needs_attention')) + '</span>' : '') + '</div>'
    + '<div class="settings-note" role="status">' + E(t(s.key)) + '</div>'
    + (acc.needs_reauth ? '' : acc.calendar_on === false
      ? '<div class="settings-note">' + E(t('tab.sistema.google.mail_only')) + '</div>'     // linked for Gmail only (SPEC §824)
      : '<div data-cals>' + cals + '</div>' + changesBlock(acc))
    + (acc.needs_reauth ? '' : driveBlockHtml(acc))                      // SPEC §862: Drive, read only
    + '<div class="set-form-row" style="flex-wrap:wrap">' + actions
    + '<button class="btn btn-sm" data-act="disconnect-open" aria-expanded="false">' + E(t('tab.sistema.google.disconnect')) + '</button></div>'
    + '<div class="settings-note" data-disc hidden>'
    + '<div role="group" aria-label="' + E(t('tab.sistema.google.disconnect')) + '">'
    + '<label><input type="radio" name="mirrors-' + E(a) + '" value="keep" checked> ' + E(t('tab.sistema.google.keep_mirrors')) + '</label><br>'
    + '<label><input type="radio" name="mirrors-' + E(a) + '" value="remove"> ' + E(t('tab.sistema.google.remove_mirrors')) + '</label></div>'
    + '<div class="set-form-row">' + btn('disconnect', 'tab.sistema.google.disconnect_confirm', 'btn-danger')
    + btn('disconnect-cancel', 'tab.sistema.google.cancel') + '</div></div></div>';
}

async function adminNote(who) {
  if (!who.is_admin) return '';
  try {
    const s = await api('/v1/google/setup', OPTS);
    const ready = [s.client_id_set, s.client_secret_set, !!s.redirect_uri, s.notify_ready, s.sync_enabled].every(Boolean);
    return '<details class="settings-note"><summary>' + E(t('tab.sistema.google.admin_title')) + '</summary>'
      + '<p>' + E(t(ready ? 'tab.sistema.google.admin_ready' : 'tab.sistema.google.admin_incomplete')) + '</p>'
      + '<p>' + E(t('tab.sistema.google.admin_redirect')) + ' <code class="copyable">' + E(s.redirect_uri || '—') + '</code></p>'
      + '<p>' + E(t('tab.sistema.google.admin_docs')) + '</p></details>';
  } catch { return ''; }
}

const section = inner => '<div class="settings-section"><div class="settings-title">' + E(t('tab.sistema.google.title'))
  + '</div>' + inner + '</div>';

export async function renderGoogleConnect(el, who) {
  if (!el || !who || !who.user_id) return;
  // Reserve the card's room before any request, so the page does not jump when it fills.
  el.innerHTML = '<div class="settings-section" style="min-height:96px" aria-busy="true"></div>';
  await finishReturn(who);
  let st;
  try {
    st = await api(base(who), OPTS);
  } catch (err) {
    // e.g. `google.web_only` on the LAN port: say so in plain words, do not break the page
    el.innerHTML = section('<p class="settings-note">' + E(errMessage(err)) + '</p>');
    return;
  }
  const admin = await adminNote(who);
  let body;
  if (!st.available) {
    body = '<p class="settings-note">' + E(t('tab.sistema.google.not_set_up')) + '</p>';
  } else if (!st.key_ready) {
    body = '<p class="settings-note">' + E(t('tab.sistema.google.no_key')) + '</p>';
  } else {
    const list = (st.accounts || []).map(accountBlock).join('')
      || '<p class="settings-note">' + E(t('tab.sistema.google.empty')) + '</p>';
    body = list + '<div class="set-form-row">' + btn('connect', 'tab.sistema.google.connect', 'btn-primary') + '</div>';
  }
  el.innerHTML = section('<p class="settings-note">' + E(t('tab.sistema.google.intro')) + '</p>' + body + admin);

  if (!el._driveWired) { el._driveWired = true; mountDrive(el, who, () => renderGoogleConnect(el, who)); }

  el.onchange = async e => {
    const sel = e.target.closest && e.target.closest('select[data-mode]');
    if (!sel) return;
    const box = sel.closest('[data-acc]');
    sel.disabled = true;
    try {
      await api(`${base(who)}/accounts/${enc(box.dataset.acc)}/calendars/${enc(sel.dataset.mode)}/mode`,
        { ...OPTS, method: 'PUT', body: { mode: sel.value } });
      toast(t(sel.value === 'twoway' ? 'tab.sistema.google.mode_twoway_started' : 'tab.sistema.google.mode_readonly_set'));
    } catch (err) {
      toast(t('tab.sistema.google.error', { message: errMessage(err) }));
    }
    await renderGoogleConnect(el, who);
  };

  el.onclick = async e => {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    const box = b.closest('[data-acc]');
    const id = box ? box.dataset.acc : '';
    if (act === 'disconnect-open' || act === 'disconnect-cancel') {
      const d = box.querySelector('[data-disc]');
      d.hidden = act === 'disconnect-cancel';
      box.querySelector('[data-act="disconnect-open"]').setAttribute('aria-expanded', String(!d.hidden));
      return;
    }
    b.disabled = true;
    try {
      if (act === 'connect' || act === 'reconnect' || act === 'allow') {
        const body = act === 'allow' ? { account_id: id, features: ['calendar_twoway'] } : (id ? { account_id: id } : {});
        const d = await api(`${base(who)}/connect`, { ...OPTS, body });
        try { sessionStorage.setItem(PENDING_KEY, JSON.stringify({ state: d.state })); } catch { /* private window */ }
        location.href = d.url;                                  // Google's consent screen, then back here
        return;
      }
      if (act === 'save') {
        const rows = [...box.querySelectorAll('[data-cal]')].map(cb => ({
          id: cb.dataset.cal, selected: cb.checked,
          name: box.querySelector(`[data-name="${CSS.escape(cb.dataset.cal)}"]`)?.value || '',
        }));
        await api(`${base(who)}/accounts/${enc(id)}/calendars`, { ...OPTS, method: 'PUT', body: choicesBody(rows) });
        toast(t('tab.sistema.google.saved'));
      } else if (act === 'sync') {
        const r = await api(`${base(who)}/accounts/${enc(id)}/sync`, { ...OPTS, method: 'POST' });
        toast(t(r && r.queued ? 'tab.sistema.google.sync_queued' : 'tab.sistema.google.nothing_to_sync'));
      } else if (act === 'stop') {
        await api(`${base(who)}/accounts/${enc(id)}/changes`, { ...OPTS, method: 'DELETE' });
        toast(t('tab.sistema.google.changes_stopped'));
      } else if (act === 'apply') {
        await api(`${base(who)}/accounts/${enc(id)}/calendars/${enc(b.dataset.cal)}/apply`, { ...OPTS, method: 'POST' });
        toast(t('tab.sistema.google.apply_queued'));
      } else if (act === 'conflicts') {
        const box2 = el.querySelector(`[data-conflicts="${CSS.escape(b.dataset.cal)}"]`);
        const d = await api(`${base(who)}/accounts/${enc(id)}/calendars/${enc(b.dataset.cal)}/conflicts`, OPTS);
        const counts = conflictCounts(d.conflicts);
        box2.innerHTML = Object.keys(counts).map(k => E(t(`tab.sistema.google.conflict.${conflictSlug(k)}`, { n: counts[k] }))).join('<br>')
          + '<br>' + E(t('tab.sistema.google.conflict_ids')) + ' ' + E(d.conflicts.slice(0, 20).map(x => x.id).join(', '));
        box2.hidden = false;
        b.setAttribute('aria-expanded', 'true');
        return;
      } else if (act === 'reload') {
        await api(`${base(who)}/accounts/${enc(id)}/calendars/refresh`, { ...OPTS, method: 'POST' });
      } else if (act === 'disconnect') {
        const mirrors = box.querySelector(`input[name="mirrors-${CSS.escape(id)}"]:checked`)?.value === 'remove' ? 'remove' : 'keep';
        await api(`${base(who)}/accounts/${enc(id)}?mirrors=${mirrors}`, { ...OPTS, method: 'DELETE' });
        toast(t('tab.sistema.google.disconnected'));
      }
      await renderGoogleConnect(el, who);
    } catch (err) {
      toast(t('tab.sistema.google.error', { message: errMessage(err) }));
      // `google.needs_reauth` changes what the card shows: draw it again
      if (err && err.code === 'google.needs_reauth') await renderGoogleConnect(el, who);
    } finally {
      if (b.isConnected) b.disabled = false;
    }
  };
}
