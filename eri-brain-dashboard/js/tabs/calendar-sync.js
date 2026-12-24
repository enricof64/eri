// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → I miei collegamenti → «Calendar sync» (docs/dev/eri-pim-twoway-sync.md). For every person, about THEIR OWN links between
 * an ERI calendar and an external one (a CalDAV server or a Google calendar).
 *
 * Everything is off by default: while the feature is off on the server the card does not show at all. A new link starts off and read
 * only. Once on, ERI brings in the other calendar's events; nothing is sent to the other calendar until a preview (what would be
 * created, updated and deleted there, and what waits for the person) has run and the link, set to «Send» or «Two-way», is turned on for
 * real. A link set to send or two-way that is still in preview touches nothing on either side.
 * When both sides changed the same event the later one wins and the other is kept as a visible «Conflict copy» in the same calendar.
 * No credential and no event text ever reaches this card: reports carry counts.
 */
import { api, errMessage } from '../api.js';
import { escHtml, toast, agoText } from '../ui.js';
import { t } from '../i18n.js';
import { DIRECTIONS, KEY, createBody, featureOff, googleChoices, linkName, linkView, patchBody, refusalSlug } from './calendar-sync-model.js';

const enc = encodeURIComponent;
const OPTS = { space: false };
const E = escHtml;
/** The person's own links (`/v1/pim/sync/links...`, passed through to eri-pim; the runner's port is not reachable from here). */
const links = (suffix, opts) => api(`/v1/pim/sync/links${suffix}`, opts);

function btn(act, key, cls) {
  return '<button class="btn btn-sm' + (cls ? ' ' + cls : '') + '" data-act="' + act + '">' + E(t(key)) + '</button>';
}

function planLine(v) {
  const p = v.plan;
  const bits = [t('tab.sistema.calsync.plan', { c: p.create, u: p.update, d: p.delete })];
  if (p.held) bits.push(t('tab.sistema.calsync.plan_held', { n: p.held }));
  if (p.conflicts) bits.push(t('tab.sistema.calsync.plan_conflicts', { n: p.conflicts }));
  return bits.join(' · ');
}

function linkRow(link, detail) {
  const v = linkView(link, detail, Date.now());
  const id = 'csync-' + link.id;
  const notes = [];
  notes.push(t(KEY.state[v.mode]));
  if (v.when) notes.push(t('tab.sistema.calsync.last_run', { when: agoText(v.when) }));
  else if (v.never) notes.push(t('tab.sistema.calsync.never_ran'));
  if (v.error) notes.push(t(KEY.err[v.error]));
  if (v.denied && v.mode !== 'off' && v.mode !== 'read') notes.push(t(KEY.denied[v.denied]));
  if (v.backoff) notes.push(t('tab.sistema.calsync.backoff'));
  const warn = v.stale ? '<div class="settings-note" role="alert" style="margin:0">' + E(t('tab.sistema.calsync.stale')) + '</div>' : '';
  const preview = v.hasPreview
    ? '<div class="settings-note" data-plan style="margin:0">' + E(t('tab.sistema.calsync.preview_of', { when: agoText(v.previewAt) })) + ' '
      + E(planLine(v)) + '</div>'
    : (link.enabled ? '<div class="settings-note" style="margin:0">' + E(t('tab.sistema.calsync.no_preview')) + '</div>' : '');
  const copies = v.conflictCopies
    ? '<div class="settings-note" style="margin:0">' + E(t('tab.sistema.calsync.conflict_copies', { n: v.conflictCopies })) + '</div>' : '';
  const opts = DIRECTIONS.map(d => '<option value="' + d + '"' + (d === link.direction ? ' selected' : '') + '>'
    + E(t(KEY.direction[d])) + '</option>').join('');
  return '<div class="settings-row" style="display:block" data-link="' + E(link.id) + '">'
    + '<div class="settings-strong">' + E(t(KEY.kind[link.kind] || KEY.kind.caldav)) + ' · ' + E(linkName(link)) + '</div>'
    + '<div class="settings-note" role="status">' + E(notes.join(' · ')) + '</div>' + warn
    + '<div class="set-form-row" style="flex-wrap:wrap;align-items:center">'
    + '<label style="display:flex;gap:8px;align-items:center" for="' + E(id) + '-on"><input type="checkbox" id="' + E(id) + '-on" data-field="enabled"'
    + (link.enabled ? ' checked' : '') + '><span>' + E(t('tab.sistema.calsync.enabled')) + '</span></label>'
    + '<label class="settings-note" style="margin:0" for="' + E(id) + '-dir">' + E(t('tab.sistema.calsync.direction_label')) + '</label>'
    + '<select class="input" id="' + E(id) + '-dir" data-field="direction">' + opts + '</select></div>'
    + preview + copies
    + '<div class="set-form-row" style="flex-wrap:wrap">'
    + btn('save', 'tab.sistema.calsync.save', 'btn-primary') + btn('preview', 'tab.sistema.calsync.preview')
    + (v.canGoLive ? btn('live', 'tab.sistema.calsync.go_live') : '')
    + (!link.dry_run && link.enabled ? btn('back_to_preview', 'tab.sistema.calsync.back_to_preview') : '')
    + btn('remove', 'tab.sistema.calsync.remove', 'btn-danger') + '</div></div>';
}

function addForm(google, caldav) {
  const g = google.length
    ? google.map(c => '<option value="' + E(c.account + '|' + c.id) + '">' + E((c.email ? c.email + ' · ' : '') + c.name) + '</option>').join('')
    : '';
  const c = caldav.calendars.length
    ? caldav.calendars.filter(x => x.writable !== false).map(x => '<option value="' + E(x.remote_ref) + '">' + E(x.name || x.remote_ref) + '</option>').join('')
    : '';
  const kinds = (c ? '<option value="caldav">' + E(t('tab.sistema.calsync.kind.caldav')) + '</option>' : '')
    + (g ? '<option value="google">' + E(t('tab.sistema.calsync.kind.google')) + '</option>' : '');
  if (!kinds) return '<p class="settings-note">' + E(t('tab.sistema.calsync.nothing_to_link')) + '</p>';
  return '<div class="set-form-row" style="flex-wrap:wrap;align-items:center" data-add>'
    + '<select class="input" data-add-kind aria-label="' + E(t('tab.sistema.calsync.add_kind')) + '">' + kinds + '</select>'
    + '<select class="input" data-add-caldav aria-label="' + E(t('tab.sistema.calsync.add_remote')) + '">' + c + '</select>'
    + '<select class="input" data-add-google aria-label="' + E(t('tab.sistema.calsync.add_remote')) + '" hidden>' + g + '</select>'
    + '<input class="input" type="text" maxlength="64" data-add-local value="calendar" aria-label="' + E(t('tab.sistema.calsync.add_local')) + '">'
    + btn('add', 'tab.sistema.calsync.add', 'btn-primary') + '</div>'
    + '<p class="settings-note">' + E(t('tab.sistema.calsync.add_note')) + '</p>';
}

const section = inner => '<div class="settings-section"><div class="settings-title">' + E(t('tab.sistema.calsync.title')) + '</div>' + inner + '</div>';

async function optional(call) {
  try { return await call(); } catch { return null; }
}

export async function renderCalendarSync(el, who) {
  if (!el || !who || !who.user_id) return;
  let list;
  try {
    list = await links(`?user_id=${enc(who.user_id)}`, OPTS);
  } catch (err) {
    // off on this server (the default): nothing to show. Any other failure is said in plain words.
    if (featureOff(err)) { el.innerHTML = ''; return; }
    el.innerHTML = section('<p class="settings-note">' + E(errMessage(err)) + '</p>');
    return;
  }
  const rowsOf = Array.isArray(list && list.links) ? list.links : [];
  const details = await Promise.all(rowsOf.map(l => optional(() => links(`/${enc(l.id)}`, OPTS))));
  const [gstate, caldav] = await Promise.all([
    optional(() => api(`/v1/users/${enc(who.user_id)}/google`, OPTS)),
    optional(() => api(`/v1/pim-sync/caldav/calendars?user_id=${enc(who.user_id)}`, OPTS)),
  ]);
  const google = googleChoices(gstate);
  const dav = { base_url: (caldav && caldav.base_url) || '', calendars: (caldav && Array.isArray(caldav.calendars)) ? caldav.calendars : [] };
  const rows = rowsOf.map((l, i) => linkRow(l, details[i])).join('')
    || '<p class="settings-note">' + E(t('tab.sistema.calsync.empty')) + '</p>';
  el.innerHTML = section('<p class="settings-note">' + E(t('tab.sistema.calsync.intro')) + '</p>' + rows + addForm(google, dav));

  const syncAdd = () => {
    const kind = el.querySelector('[data-add-kind]');
    if (!kind) return;
    el.querySelector('[data-add-caldav]').hidden = kind.value !== 'caldav';
    el.querySelector('[data-add-google]').hidden = kind.value !== 'google';
  };
  syncAdd();

  el.onchange = e => { if (e.target.closest && e.target.closest('[data-add-kind]')) syncAdd(); };
  el.onclick = async e => {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    const row = b.closest('[data-link]');
    const id = row ? row.dataset.link : '';
    const link = rowsOf.find(l => l.id === id);
    b.disabled = true;
    try {
      if (act === 'add') {
        const kind = el.querySelector('[data-add-kind]').value;
        const local = el.querySelector('[data-add-local]').value;
        let form;
        if (kind === 'google') {
          const [account, cal] = (el.querySelector('[data-add-google]').value || '|').split('|');
          form = { kind, account_ref: account, remote_ref: cal, calendar: local };
        } else {
          form = { kind, remote_ref: el.querySelector('[data-add-caldav]').value, base_url: dav.base_url, calendar: local };
        }
        const body = createBody(form);
        if (!body) { toast(t('tab.sistema.calsync.add_incomplete')); return; }
        await links(`?user_id=${enc(who.user_id)}`, { ...OPTS, body });
        toast(t('tab.sistema.calsync.added'));
      } else if (!link) {
        return;
      } else if (act === 'save') {
        const form = { enabled: row.querySelector('[data-field="enabled"]').checked, direction: row.querySelector('[data-field="direction"]').value };
        const body = patchBody(link, form);
        if (Object.keys(body).length) await links(`/${enc(id)}`, { ...OPTS, method: 'PATCH', body });
        toast(t('tab.sistema.calsync.saved'));
      } else if (act === 'preview') {
        // a preview: back in preview mode, switched on, so the next run computes the plan and writes nothing
        await links(`/${enc(id)}`, { ...OPTS, method: 'PATCH', body: { enabled: true, dry_run: true } });
        toast(t('tab.sistema.calsync.preview_queued'));
      } else if (act === 'live') {
        await links(`/${enc(id)}`, { ...OPTS, method: 'PATCH', body: { dry_run: false } });
        toast(t('tab.sistema.calsync.live_on'));
      } else if (act === 'back_to_preview') {
        await links(`/${enc(id)}`, { ...OPTS, method: 'PATCH', body: { dry_run: true } });
        toast(t('tab.sistema.calsync.preview_queued'));
      } else if (act === 'remove') {
        await links(`/${enc(id)}`, { ...OPTS, method: 'DELETE' });
        toast(t('tab.sistema.calsync.removed'));
      }
      await renderCalendarSync(el, who);
    } catch (err) {
      toast(t(KEY.refused[refusalSlug(err)], { message: errMessage(err) }));
    } finally {
      if (b.isConnected) b.disabled = false;
    }
  };
}
