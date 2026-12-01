// SPDX-License-Identifier: AGPL-3.0-only
/** Impostazioni → Visibilità: who sees whom (explicit member/reader grants). */
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { n, t } from '../i18n.js';
import { S, fmtDt, sect } from './core.js';

// ── 3b. Visibilità — who sees whom ───────────────────────────────────────────
// The model is a single table of explicit grants, with two modes:
//   member → the subject joins a shared group (alice → family): this is how two
//            people "join under family".
//   reader → the subject can read the object's data (alice → assistant): this is
//            how an AI assistant, which has its own memories and persona, is
//            visible to one person and not to another. With group membership
//            alone it was not expressible: whoever was in family saw everything
//            in family, full stop.
// Isolation is the default: without grants nobody sees anybody else.
//
// COEXISTENCE WITH THE «groups» BUTTON OF THE UTENTI SECTION.
// They are two views on the same table row, not two stores to keep in sync.
// That button does PATCH /v1/users/{uid} {memberships:[…]} and the registry
// rewrites exactly that user's `member` grants (verified: assistant has
// memberships ['family'] and one and only one grant assistant→family/member).
// Practical differences, and the reason both stay:
//   · «groups» replaces the whole set in one go, handy for a new user;
//   · here one grant at a time is added or revoked, and the `reader` ones are
//     seen, which that button cannot even represent.
// Neither keeps local state: after every action it is re-read from the server,
// so they cannot diverge on screen.
//
// Note on the POST: it is an upsert. Re-granting an existing grant does not
// fail, but rewrites its `granted_by` with `api:<actor>`. This is why the UI
// never offers an object that is already granted: it is useless and erases the
// provenance.

// The three `kind`s are API identifiers: the translation lives under user.kind.*
// (docs/i18n.md §3), not in a parallel map here.
const VIS_ICON = { human: '👤', shared: '⚭', agent: '🤖' };

// `granted_by` is the only hint about *why* a permission exists: telling a row
// born from the initial migration from one granted by hand avoids revoking by
// mistake something the system expects to find.
function grantOrigin(g) {
  const by = String(g.granted_by || '');
  // A whole sentence per case, not concatenated fragments: word order is not
  // universal (docs/i18n.md §3).
  const when = g.created_at ? fmtDt(g.created_at) : '';
  if (by.startsWith('migration:'))
    return t('tab.sistema.grant.origin_migration', { source: by.slice(10) });
  if (by.startsWith('api:'))
    return when ? t('tab.sistema.grant.origin_api_when', { actor: by.slice(4), when })
                : t('tab.sistema.grant.origin_api', { actor: by.slice(4) });
  // `origin_generic` and not `origin_other`: `_other` is a reserved CLDR plural
  // category, and the linter would read the key as the plural form of `origin`
  // and demand the other forms. The linter flagged it before the commit.
  if (!by) return t('tab.sistema.grant.origin_unknown');
  return when ? t('tab.sistema.grant.origin_generic_when', { origin: by, when })
              : t('tab.sistema.grant.origin_generic', { origin: by });
}

async function loadVisibilita() {
  const users = ((await api('/v1/users/')).results || []).filter(u => u.active);
  // One call per user: they are units, not thousands, and each carries with it
  // the `scopes` already computed by the server — which is the datum that really matters.
  const payloads = await Promise.all(users.map(u =>
    api(`/v1/users/${encodeURIComponent(u.user_id)}/grants`).catch(e => ({ error: e.message }))));
  const by = {};
  users.forEach((u, i) => { by[u.user_id] = payloads[i] || {}; });
  return { users, by };
}

const outgoing = (p, mode) => (p?.grants || []).filter(g => g.direction === 'outgoing' && g.mode === mode);

const incoming = (p, mode) => (p?.grants || []).filter(g => g.direction === 'incoming' && g.mode === mode);

export async function renderVisibilita(body) {
  const { users, by } = await loadVisibilita();
  const byId = Object.fromEntries(users.map(u => [u.user_id, u]));
  // Columns ordered people → groups → assistants: the assistants' columns sit at
  // the bottom, all close together, because that is where one looks for the
  // question «who sees this agent?».
  const ord = { human: 0, shared: 1, agent: 2 };
  const cols = [...users].sort((a, b) => (ord[a.kind] ?? 9) - (ord[b.kind] ?? 9)
    || a.user_id.localeCompare(b.user_id));
  const rows = cols.filter(u => u.kind !== 'shared');

  body.innerHTML = `
    ${sect(t('tab.sistema.vis.matrix_title'), visMatrix(rows, cols, by) + `
      <div class="settings-note">${escHtml(t('tab.sistema.vis.matrix_legend'))}</div>`)}

    ${visCards(rows, cols, by, byId)}

    ${sect(t('tab.sistema.vis.groups_title'), cols.filter(u => u.kind === 'shared')
      .map(g => visGroupCard(g, by[g.user_id])).join('') ||
      `<div class="settings-note">${escHtml(t('tab.sistema.vis.no_groups'))}</div>`)}

    <div class="settings-note">${escHtml(t('tab.sistema.vis.isolation_note'))}</div>`;
}

function visMatrix(rows, cols, by) {
  if (!rows.length) return `<div class="empty">${escHtml(t('tab.sistema.vis.no_subjects'))}</div>`;
  const cell = (subj, obj) => {
    if (subj === obj) return `<td class="num vis-self" title="${escHtml(t('tab.sistema.vis.self'))}">·</td>`;
    const p = by[subj] || {};
    const g = (p.grants || []).find(x => x.direction === 'outgoing' && x.object === obj);
    if (g) {
      const isM = g.mode === 'member';
      return `<td class="num ${isM ? 'vis-m' : 'vis-r'}"
        title="${escHtml(t('tab.sistema.vis.cell_title', { subject: subj, object: obj,
          mode: t(isM ? 'tab.sistema.vis.member' : 'tab.sistema.vis.reader'),
          origin: grantOrigin(g) }))}"
        >${isM ? '⚭' : '👁'}</td>`;
    }
    // No direct grant but the scope is there anyway: derived, not revocable here.
    if ((p.scopes || []).includes(obj))
      return `<td class="num vis-ind" title="${escHtml(t('tab.sistema.vis.derived'))}">◦</td>`;
    return '<td class="num vis-no">—</td>';
  };
  return `<div class="set-scroll"><table class="set-table vis-matrix">
    <tr><th>${escHtml(t('tab.sistema.vis.col_subject'))}</th>${cols.map(c =>
      `<th class="num${c.kind === 'agent' ? ' vis-th-agent' : ''}">${escHtml(VIS_ICON[c.kind] || '')} ${escHtml(c.user_id)}</th>`).join('')}
      <th class="num">${escHtml(t('tab.sistema.vis.col_scope'))}</th></tr>
    ${rows.map(r => `<tr>
      <td>${escHtml(VIS_ICON[r.kind] || '')} ${escHtml(r.user_id)}</td>
      ${cols.map(c => cell(r.user_id, c.user_id)).join('')}
      <td class="num"><b>${n((by[r.user_id]?.scopes || []).length)}</b></td></tr>`).join('')}
  </table></div>`;
}

// One card per subject: the three questions («which groups am I in», «which
// assistants do I read», «who reads me») plus the resulting set of scopes,
// which is the only check that counts — if after a grant the scope does not
// show up there, the grant did not have the intended effect.
function visCards(rows, cols, by, byId) {
  return rows.map(u => {
    const p = by[u.user_id] || {};
    if (p.error) return sect(`${VIS_ICON[u.kind] || ''} ${u.user_id}`,
      `<div class="settings-err">${escHtml(t('tab.sistema.vis.grants_unreadable', { message: p.error }))}</div>`);

    const memb = outgoing(p, 'member');
    const read = outgoing(p, 'reader');
    const inR  = incoming(p, 'reader');

    // Legal options only: `member` is valid solely towards a user of
    // kind='shared', and a grant towards oneself the server rejects with 422.
    const freeGroups = cols.filter(c => c.kind === 'shared'
      && c.user_id !== u.user_id && !memb.some(g => g.object === c.user_id));
    // For `reader` the groups are excluded: the server would accept them, but a
    // reader of a group is an ambiguous way of saying "member" and we would have two
    // roads for the same thing. One intention, one action.
    const freeRead = cols.filter(c => c.kind !== 'shared'
      && c.user_id !== u.user_id && !read.some(g => g.object === c.user_id));

    const grantLine = (g, verbo) => `
      <div class="vis-grant">
        <span class="vis-obj">${escHtml(VIS_ICON[byId[g.object]?.kind] || '')} ${escHtml(g.object)}</span>
        <span class="vis-origin">${escHtml(grantOrigin(g))}</span>
        <button class="btn btn-danger btn-sm" data-action="grant-revoke"
                data-subject="${escHtml(g.subject)}" data-object="${escHtml(g.object)}"
                data-mode="${escHtml(g.mode)}" data-what="${escHtml(verbo)}">${escHtml(t('tab.sistema.vis.revoke'))}</button>
      </div>`;

    const adder = (mode, opts, label, hint) => opts.length ? `
      <div class="vis-add">
        <select class="search-input" data-grant-select="${escHtml(u.user_id)}-${mode}"
                aria-label="${escHtml(label)}">
          ${opts.map(o => `<option value="${escHtml(o.user_id)}">${escHtml(VIS_ICON[o.kind] || '')} ${escHtml(o.user_id)} — ${escHtml(o.display_name)}</option>`).join('')}
        </select>
        <button class="btn btn-primary btn-sm" data-action="grant-add"
                data-uid="${escHtml(u.user_id)}" data-mode="${mode}">${escHtml(label)}</button>
        <span class="settings-note" style="margin:0">${escHtml(hint)}</span>
      </div>` : `<div class="settings-note">${escHtml(t('tab.sistema.vis.nothing_to_add', { hint }))}</div>`;

    return sect(t('tab.sistema.vis.card_title', { icon: VIS_ICON[u.kind] || '', user: u.user_id,
        name: u.display_name, kind: t(`user.kind.${u.kind}`, null, u.kind) }), `
      <div class="settings-row"><span class="settings-key">${escHtml(t('tab.sistema.vis.scopes'))}</span>
        <span class="settings-val">${(p.scopes || []).map(sc =>
          `<i class="vis-chip${sc === u.user_id ? ' vis-chip-self' : ''}">${escHtml(sc)}</i>`).join('') ||
          `<span class="settings-dim">${escHtml(t('tab.sistema.vis.none'))}</span>`}</span></div>

      <div class="settings-row"><span class="settings-key">${escHtml(t('tab.sistema.vis.member_of'))}</span>
        <span class="settings-val">${memb.map(g => grantLine(g, t('tab.sistema.vis.what_membership'))).join('') ||
          `<span class="settings-dim">${escHtml(t('tab.sistema.vis.no_group'))}</span>`}
          ${adder('member', freeGroups, t('tab.sistema.vis.add_to_group'),
            t('tab.sistema.vis.add_to_group_hint'))}</span></div>

      <div class="settings-row"><span class="settings-key">${escHtml(t('tab.sistema.vis.can_read'))}</span>
        <span class="settings-val">${read.map(g => grantLine(g, t('tab.sistema.vis.what_reading'))).join('') ||
          `<span class="settings-dim">${escHtml(t('tab.sistema.vis.no_reading'))}</span>`}
          ${adder('reader', freeRead, t('tab.sistema.vis.grant_reading'),
            t('tab.sistema.vis.grant_reading_hint'))}</span></div>

      <div class="settings-row"><span class="settings-key">${escHtml(t('tab.sistema.vis.who_reads', { user: u.user_id }))}</span>
        <span class="settings-val">${inR.map(g =>
          `<div class="vis-grant">
             <span class="vis-obj">${escHtml(VIS_ICON[byId[g.subject]?.kind] || '')} ${escHtml(g.subject)}</span>
             <span class="vis-origin">${escHtml(grantOrigin(g))}</span>
             <button class="btn btn-danger btn-sm" data-action="grant-revoke"
                     data-subject="${escHtml(g.subject)}" data-object="${escHtml(g.object)}"
                     data-mode="reader" data-what="${escHtml(t('tab.sistema.vis.what_reading'))}">${escHtml(t('tab.sistema.vis.revoke'))}</button>
           </div>`).join('') ||
          `<span class="settings-dim">${escHtml(t(memb.length
            ? 'tab.sistema.vis.nobody_reads_but_groups'
            : 'tab.sistema.vis.nobody_reads', { user: u.user_id }))}</span>`}</span></div>`);
  }).join('');
}

// Groups receive no commands: a group does not "grant", it is populated from
// its members' side. Here we only show who is in it, with the revoke, so
// «remove Bob from family» can also be done starting from the group.
function visGroupCard(g, p) {
  const membri = incoming(p, 'member');
  return `<div class="settings-row"><span class="settings-key">${escHtml(VIS_ICON.shared)} ${escHtml(g.user_id)}</span>
    <span class="settings-val">
      <div class="settings-note settings-tight">${escHtml(g.display_name)}</div>
      ${membri.map(x => `
        <div class="vis-grant">
          <span class="vis-obj">${escHtml(x.subject)}</span>
          <span class="vis-origin">${escHtml(grantOrigin(x))}</span>
          <button class="btn btn-danger btn-sm" data-action="grant-revoke"
                  data-subject="${escHtml(x.subject)}" data-object="${escHtml(x.object)}"
                  data-mode="member" data-what="${escHtml(t('tab.sistema.vis.what_membership'))}">${escHtml(t('tab.sistema.vis.revoke'))}</button>
        </div>`).join('') || `<span class="settings-dim">${escHtml(t('tab.sistema.vis.no_members'))}</span>`}
    </span></div>`;
}

export async function addGrant(uid, mode) {
  const sel = S.root?.querySelector(`[data-grant-select="${CSS.escape(uid + '-' + mode)}"]`);
  const object = sel?.value;
  if (!object) { toast(t('tab.sistema.vis.no_recipient')); return; }
  try {
    await api(`/v1/users/${encodeURIComponent(uid)}/grants`, { body: { object, mode } });
    toast(t(mode === 'member' ? 'tab.sistema.vis.now_member' : 'tab.sistema.vis.now_reader',
            { subject: uid, object }));
    await S.renderSection();   // re-read from the server: never trust local state
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}

export async function revokeGrant(subject, object, mode, what) {
  // Mandatory confirmation: a revoke makes data disappear from somebody's
  // searches, and it is an effect nobody notices until it is needed.
  if (!confirm(
      t('tab.sistema.vis.confirm_revoke', { what, object, subject }) + '\n' +
      t(mode === 'member' ? 'tab.sistema.vis.confirm_member_effect'
                          : 'tab.sistema.vis.confirm_reader_effect', { subject, object }) + '\n' +
      t('tab.sistema.vis.confirm_no_data_lost'))) return;
  try {
    await api(`/v1/users/${encodeURIComponent(subject)}/grants/${encodeURIComponent(object)}?mode=${encodeURIComponent(mode)}`,
      { method: 'DELETE' });
    toast(t('tab.sistema.vis.revoked', { subject, object }));
    await S.renderSection();
  } catch (e) { toast(t('tab.sistema.error', { message: errMessage(e) })); }
}
