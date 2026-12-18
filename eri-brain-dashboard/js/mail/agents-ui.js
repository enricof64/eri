// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail, the agents' mailboxes (SPEC §941.5F): READ ONLY. Not a mailbox: a timeline per agent of what it did with the mail it received
 * (replied, drafted for approval, filed, proposed, discarded, what a dry run would have done), a filter by outcome, and one entry in
 * full with the mail it answered shown as plain text. There is no compose, no delete and no move here. The only buttons that act are
 * Approve and Reject on a reply draft that is still waiting: they call the owner's existing routes, nothing new.
 *
 * Mail text is untrusted: it goes in with `textContent` only, in a block that says so; links are never links (the server already reduces
 * them to «[link: host]»); there is no iframe and no image. Loading, empty and error states; every outcome is a word as well as an icon.
 *
 * `mountAgents(root, { client, t, lang, doc, win })` -> `{ refresh, destroy }`.
 */
import { makeEl, stateBox } from './dom.js';
import * as A from './agents-model.js';

export function mountAgents(root, { client, t, lang = 'en', doc = document, win = window }) {
  const h = makeEl(doc);
  const { el, icon } = h;
  const st = { loading: true, error: '', agents: [], agent: '', filter: '', items: [], next: null, listLoading: false, entry: null, entryError: '', entryLoading: false, busy: false, msg: '' };
  let destroyed = false, gen = 0;
  const code = e => String((e && e.code) || '').replace('mail.', '');
  const errText = e => t(`tab.posta.ag.error.${['no_agents', 'person_only', 'rate', 'disabled'].includes(code(e)) ? code(e) : 'generic'}`);

  async function load() {
    st.loading = true; draw();
    try {
      const d = await client.agents();
      st.agents = d.agents || [];
      if (!st.agents.some(a => a.id === st.agent)) st.agent = (st.agents[0] || {}).id || '';
      st.error = '';
    } catch (e) { st.error = errText(e); st.agents = []; }
    st.loading = false; draw();
    if (st.agent) loadTimeline();
  }
  async function loadTimeline(append = false) {
    if (!st.agent) return;
    const my = ++gen;
    st.listLoading = true; draw();
    try {
      const d = await client.agentTimeline(st.agent, { outcome: st.filter || undefined, before: append ? st.next : undefined, limit: 50 });
      if (my !== gen) return;
      st.items = append ? [...st.items, ...d.items.filter(i => !st.items.some(x => x.id === i.id))] : d.items;
      st.next = d.next_before || null; st.error = '';
    } catch (e) { if (my === gen) st.error = errText(e); }
    st.listLoading = false; draw();
  }
  async function open(item) {
    st.entry = null; st.entryError = ''; st.entryLoading = true; st.msg = ''; draw();
    try { st.entry = await client.agentEntry(st.agent, item.id); } catch (e) { st.entryError = errText(e); }
    st.entryLoading = false; draw();
  }
  async function decide(action) {
    const e = st.entry;
    if (!e || !A.canDecide(e) || st.busy) return;
    if (action === 'approve' && !win.confirm(t('tab.posta.ag.approve_confirm'))) return;
    st.busy = true; st.msg = ''; draw();
    try {
      await client.draftAction(e.draft.id, action);
      st.msg = t(`tab.posta.ag.${action}_done`);
      await open(e); await loadTimeline();
    } catch (x) { st.error = errText(x); }
    st.busy = false; draw();
  }
  // ── pieces ────────────────────────────────────────────────────────────────
  function agentList() {
    const ul = el('ul', { class: 'pm-ag-list', 'aria-label': t('tab.posta.ag.agents') });
    for (const a of st.agents) {
      const on = a.id === st.agent;
      ul.appendChild(el('li', {}, el('button', { type: 'button', class: 'pm-ag' + (on ? ' on' : ''), 'aria-current': on ? 'true' : null, onclick: () => { st.agent = a.id; st.filter = ''; st.entry = null; st.items = []; loadTimeline(); } },
        el('span', { class: 'pm-ag-name' }, icon('smart_toy'), el('span', { text: a.label })),
        a.address ? el('span', { class: 'pm-box-addr', text: a.address }) : null,
        el('span', { class: 'pm-badges' }, el('span', { class: 'pm-badge', text: t(`tab.posta.ag.kind.${A.kindKey(a)}`) }),
          el('span', { class: 'pm-badge', title: t(`tab.posta.ag.mode_hint.${A.modeKey(a)}`), text: t(`tab.posta.ag.mode.${A.modeKey(a)}`) }),
          a.pending ? el('span', { class: 'pm-badge pm-chip--warn', text: t('tab.posta.ag.pending_n', { n: a.pending }) }) : null),
        el('span', { class: 'pm-note', text: A.countFacts(a).map(c => t('tab.posta.ag.count', { n: c.n, what: t(`tab.posta.ag.outcome.${c.outcome}`) })).join(' · ') || t('tab.posta.ag.nothing_yet') }))));
    }
    return el('nav', { class: 'pm-ag-side' }, ul);
  }

  function chips() {
    const row = el('div', { class: 'pm-chips-row', role: 'group', 'aria-label': t('tab.posta.ag.filter_label') });
    for (const f of A.FILTERS) {
      const on = f === st.filter;
      row.appendChild(el('button', { type: 'button', class: 'btn pm-fchip' + (on ? ' on' : ''), 'aria-pressed': on ? 'true' : 'false', onclick: () => { st.filter = f; st.entry = null; loadTimeline(); },
        text: t(`tab.posta.ag.filter.${f || 'all'}`) }));
    }
    return row;
  }

  function did(e) {
    return A.didParts(e).map(p => t(`tab.posta.ag.${p.key}`, p.vars)).join(' · ');
  }

  function timeline() {
    const wrap = el('section', { class: 'pm-ag-main', 'aria-label': t('tab.posta.ag.timeline') }, chips());
    const a = st.agents.find(x => x.id === st.agent);
    if (a && a.mode !== 'live') wrap.appendChild(el('p', { class: 'pm-note', role: 'note', text: t('tab.posta.ag.dry_note') }));
    if (st.listLoading && !st.items.length) { wrap.appendChild(stateBox(h, t, 'loading')); return wrap; }
    if (!st.items.length && !st.error) { wrap.appendChild(stateBox(h, t, 'empty', st.filter ? t('tab.posta.ag.empty_filter') : t('tab.posta.ag.empty'))); return wrap; }
    for (const day of A.byDay(st.items)) {
      wrap.appendChild(el('h3', { class: 'pm-ag-day', text: day.day }));
      const ol = el('ol', { class: 'pm-ag-tl' });
      for (const it of day.items) {
        const o = A.outcomeOf(it); const meta = A.OUTCOME[o];
        const on = st.entry && st.entry.id === it.id;
        ol.appendChild(el('li', {}, el('button', { type: 'button', class: 'pm-ag-ev tone-' + meta.tone + (on ? ' on' : ''), 'aria-current': on ? 'true' : null, onclick: () => open(it) },
          el('span', { class: 'pm-ag-when', text: A.whenLabel(it.ts, new Date(), lang) }),
          el('span', { class: 'pm-ag-out' }, icon(meta.icon), el('span', { text: t(`tab.posta.ag.filter.${o}`) })),
          el('span', { class: 'pm-ag-did', text: did(it) }),
          el('span', { class: 'pm-note', text: [it.from_domain, it.category && it.category !== 'trigger' ? t('tab.posta.ag.kind_of', { k: it.category }) : '', it.reason].filter(Boolean).join(' · ') }),
          it.pending ? el('span', { class: 'pm-chip pm-chip--warn', text: t('tab.posta.ag.needs_you') }) : null)));
      }
      wrap.appendChild(ol);
    }
    if (st.next) wrap.appendChild(el('button', { type: 'button', class: 'btn pm-more', disabled: st.listLoading ? '' : null, onclick: () => loadTimeline(true), text: t('tab.posta.more') }));
    return wrap;
  }

  function detail() {
    const box = el('section', { class: 'pm-ag-detail', 'aria-label': t('tab.posta.ag.detail') });
    if (st.entryLoading) { box.appendChild(stateBox(h, t, 'loading')); return box; }
    if (st.entryError) { box.appendChild(stateBox(h, t, 'error', st.entryError)); return box; }
    const e = st.entry;
    if (!e) { box.appendChild(el('div', { class: 'empty', text: t('tab.posta.ag.pick') })); return box; }
    const o = A.outcomeOf(e);
    box.appendChild(el('h3', { text: t(`tab.posta.ag.filter.${o}`) + (e.shadow ? ' · ' + t('tab.posta.ag.shadow_tag') : '') }));
    box.appendChild(el('p', { text: did(e) }));
    const rows = el('dl', { class: 'pm-ag-facts' });
    const fact = (k, v) => { if (v !== '' && v !== null && v !== undefined) rows.appendChild(el('dt', { text: t(`tab.posta.ag.f.${k}`) })), rows.appendChild(el('dd', { text: String(v) })); };
    fact('time', A.whenLabel(e.ts, new Date(), lang)); fact('from', e.from_domain); fact('kind', e.category); fact('mode', e.reply_mode);
    fact('actions', (e.actions || []).join(', ')); fact('tools', (e.tools || []).join(', ') || (e.tools_denied ? '' : '')); fact('denied', e.tools_denied ? String(e.tools_denied) : '');
    fact('reason', e.reason); fact('task', e.task); fact('warning', e.warning); fact('error', e.error);
    box.appendChild(rows);
    if (e.summary) box.appendChild(el('div', {}, el('h4', { text: t('tab.posta.ag.summary') }), el('p', { class: 'pm-text', text: e.summary }), el('p', { class: 'pm-note', text: t('tab.posta.ag.summary_note') })));
    else if (!e.texts_kept) box.appendChild(el('p', { class: 'pm-note', text: t('tab.posta.ag.texts_not_kept') }));
    if (e.reply_text) {
      box.appendChild(el('div', {}, el('h4', { text: t('tab.posta.ag.reply') + (e.draft ? ` (${t(`tab.posta.ag.did.draft.${e.draft.state}`)})` : '') }), el('div', { class: 'pm-text pm-quote', text: e.reply_text })));
    }
    if (A.canDecide(e)) box.appendChild(el('div', { class: 'pm-actions' },
      el('button', { type: 'button', class: 'btn btn-primary', disabled: st.busy ? '' : null, onclick: () => decide('approve'), text: t('tab.posta.ag.approve') }),
      el('button', { type: 'button', class: 'btn', disabled: st.busy ? '' : null, onclick: () => decide('reject'), text: t('tab.posta.ag.reject') })));
    if (e.proposed) box.appendChild(el('p', { class: 'pm-note', text: t('tab.posta.ag.proposed_note') }));
    if (st.msg) box.appendChild(el('p', { class: 'pm-note', role: 'status', text: st.msg }));
    box.appendChild(mail(e));
    return box;
  }

  function mail(e) {
    const m = e.message || {};
    const sec = el('div', { class: 'pm-ag-mail' }, el('h4', { text: t('tab.posta.ag.mail') }));
    if (!m.available) { sec.appendChild(el('p', { class: 'pm-note', text: t(m.gone ? 'tab.posta.ag.mail_gone' : 'tab.posta.ag.mail_none') })); return sec; }
    sec.appendChild(el('p', { class: 'pm-note', role: 'note', text: t('tab.posta.ag.mail_untrusted') }));
    for (const [k, v] of [['from', m.from], ['to', m.to], ['subject', m.subject], ['date', m.date]]) if (v) sec.appendChild(el('p', { class: 'pm-mmeta' }, el('strong', { text: t(`tab.posta.ag.f.${k}`) + ': ' }), v));
    sec.appendChild(el('div', { class: 'pm-text pm-quote', text: m.text || '' }));
    if ((m.attachments || []).length) sec.appendChild(el('p', { class: 'pm-note', text: t('tab.posta.ag.attachments', { names: m.attachments.join(', ') }) }));
    return sec;
  }

  function draw() {
    if (destroyed) return;
    h.clear(root);
    root.appendChild(el('h2', { class: 'pm-screen-title', text: t('tab.posta.ag.title') }));
    root.appendChild(el('p', { class: 'pm-note', text: t('tab.posta.ag.intro') }));
    if (st.loading) { root.appendChild(stateBox(h, t, 'loading')); return; }
    if (st.error) root.appendChild(stateBox(h, t, 'error', st.error));
    if (!st.agents.length) { root.appendChild(stateBox(h, t, 'empty', t('tab.posta.ag.none'))); return; }
    root.appendChild(el('div', { class: 'pm-ag-body' }, agentList(), timeline(), detail()));
  }

  load();
  return { refresh: load, destroy() { destroyed = true; }, get state() { return st; } };
}
