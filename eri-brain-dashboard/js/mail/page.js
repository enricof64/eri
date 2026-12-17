// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (SPEC §941.6), the page: mailboxes, folders and smart views, the message list, the thread, search. READ ONLY
 * (slice 1): there is no compose, flag, archive or move here, and no control for one.
 *
 * Every piece of mail text goes in with `textContent` / `createElement`: no template, no `innerHTML`, so a subject or a
 * body can never become markup. The formatted version of a message is shown ONLY in `<iframe sandbox="" src>` with the
 * server's sanitised document loaded by `src` (its own CSP header, never `srcdoc`): no scripts, no network, no remote images. Links in the cleaned text
 * open in a new tab with `rel="noopener noreferrer"` and show their real host.
 *
 * `mount(root, { client, t, lang, doc, win })`: everything the page touches is injected, so the node test drives it with a
 * tiny fake DOM. Returns `{ refresh, destroy }`.
 */
import * as M from './model.js';
import { attachmentUrl, htmlUrl } from './client.js';
import { keyAction, SHORTCUTS } from './shortcuts.js';
import { makeEl } from './dom.js';
import { createOrganise } from './organise-ui.js';
import * as O from './organise-model.js';

const POLL_MS = 60000;

export function mount(root, { client, t, lang = 'en', doc = document, win = window, gotoSettings, cards = null } = {}) {
  let s = M.initialState();
  const el = (tag, props = {}, ...kids) => {
    const n = doc.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === 'class') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : String(v));
    }
    for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) n.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c);
    return n;
  };
  const icon = name => el('span', { class: 'ms', 'aria-hidden': 'true', text: name });
  const htmlOn = new Set();
  let timer = null, seq = '', helpOpen = false, gen = 0, destroyed = false;
  let screen = 'mail', sub = null, agentsOn = false;        // agentsOn: the server has an agent mailbox this person may see (SPEC §941.5F)                       // 'mail' | 'copy' | 'rules': the screens of slices 2-5 replace the three panes
  const h = makeEl(doc);
  const org = createOrganise({ h, t, client, win, getBox: () => box(), getMailbox: () => s.mailbox, cards, redraw: () => render(),
    afterAction: (action, item) => {
      if (item && O.leavesList(action)) { s = M.reduce(s, { type: 'pane', pane: 'list' }); s = { ...s, selected: '', thread: null }; }
      loadFolders(); loadList(); if (item && !O.leavesList(action)) refreshThread();
    } });
  const box = () => (s.mailboxes || []).find(m => m.id === s.mailbox) || null;
  const dispatch = a => { s = M.reduce(s, a); render(); };
  const errKey = e => (e && e.code && ['mail.needs_reauth', 'mail.rate_limited', 'mail.login_failed', 'mail.unreachable', 'mail.store_unavailable', 'mail.unsupported'].includes(e.code)) ? e.code.replace('mail.', '') : 'generic';

  // ── the shell, built once ─────────────────────────────────────────────────
  const search = el('input', { class: 'input pm-search', type: 'search', 'aria-label': t('tab.posta.search'), placeholder: t('tab.posta.search'), autocomplete: 'off', spellcheck: 'false', maxlength: '500' });
  search.addEventListener('keydown', e => { if (e.key === 'Enter') dispatch({ type: 'query', query: search.value.trim() }), loadList(); if (e.key === 'Escape') { search.value = ''; search.blur(); } });
  const syncText = el('span', { class: 'pm-sync', role: 'status' });
  const refreshBtn = el('button', { type: 'button', class: 'btn pm-iconbtn', title: t('tab.posta.refresh'), 'aria-label': t('tab.posta.refresh'), onclick: () => doSync() }, icon('refresh'));
  const menuBtn = el('button', { type: 'button', class: 'btn pm-iconbtn pm-menubtn', title: t('tab.posta.mailboxes'), 'aria-label': t('tab.posta.mailboxes'), onclick: () => dispatch({ type: 'pane', pane: 'sidebar' }) }, icon('menu'));
  const composeBtn = el('button', { type: 'button', class: 'btn pm-iconbtn', title: t('tab.posta.org.compose'), 'aria-label': t('tab.posta.org.compose'), onclick: () => { setScreen('mail'); org.openCompose('new'); } }, icon('edit'));
  const copyBtn = el('button', { type: 'button', class: 'btn pm-iconbtn', title: t('tab.posta.copy.open'), 'aria-label': t('tab.posta.copy.open'), onclick: () => setScreen(screen === 'copy' ? 'mail' : 'copy') }, icon('lock'));
  const rulesBtn = el('button', { type: 'button', class: 'btn pm-iconbtn', title: t('tab.posta.rules.open'), 'aria-label': t('tab.posta.rules.open'), onclick: () => setScreen(screen === 'rules' ? 'mail' : 'rules') }, icon('filter_list'));
  const agentsBtn = el('button', { type: 'button', class: 'btn pm-iconbtn pm-off', title: t('tab.posta.ag.open'), 'aria-label': t('tab.posta.ag.open'), onclick: () => setScreen(screen === 'agents' ? 'mail' : 'agents') }, icon('smart_toy'));
  const head = el('div', { class: 'pm-head' }, menuBtn, search, syncText, composeBtn, copyBtn, rulesBtn, agentsBtn, refreshBtn);
  const side = el('nav', { class: 'pm-side', 'aria-label': t('tab.posta.mailboxes') });
  const list = el('section', { class: 'pm-list', 'aria-label': t('tab.posta.messages') });
  const pane = el('section', { class: 'pm-thread', 'aria-label': t('tab.posta.thread') });
  const body = el('div', { class: 'pm-body' }, side, list, pane);
  const screenRoot = el('div', { class: 'pm-screen' });
  const page = el('div', { class: 'pm', 'data-pane': 'list' }, head, body, screenRoot);
  root.textContent = '';
  root.appendChild(page);

  // ── rendering ─────────────────────────────────────────────────────────────
  const clear = n => { while (n.firstChild) n.removeChild(n.firstChild); };

  function badgeRow(m) {
    const b = M.badges(m);
    const row = el('div', { class: 'pm-badges' });
    if (b.agent) row.appendChild(el('span', { class: 'pm-badge pm-badge--agent', title: t('tab.posta.badge.agent_hint') }, icon('smart_toy'), t('tab.posta.badge.agent')));
    row.appendChild(el('span', { class: 'pm-badge', 'data-kind': 'storage', title: t(`tab.posta.mode_hint.${b.storage}`) }, icon(b.storage === 'live' ? 'cloud' : 'lock'), t(`tab.posta.mode.${b.storage}`)));
    row.appendChild(el('span', { class: 'pm-badge', 'data-kind': 'depth', title: t('tab.posta.depth_hint.connect') }, icon('visibility'), t(`tab.posta.depth.${b.depth}`)));
    row.appendChild(el('span', { class: 'pm-badge', 'data-kind': 'audience', title: t('tab.posta.aud_hint') }, t(`tab.posta.aud.${b.audience}`) + (b.agents ? ` ${t('tab.posta.aud.plus_agents', { n: b.agents })}` : '')));
    return row;
  }

  function renderSide() {
    clear(side);
    if (!s.mailboxes) return;
    for (const m of s.mailboxes) {
      const cur = m.id === s.mailbox;
      const head1 = el('button', { type: 'button', class: 'pm-box' + (cur ? ' on' : ''), 'aria-current': cur ? 'true' : null, onclick: () => selectMailbox(m.id) },
        el('span', { class: 'pm-box-name', text: m.label || m.address || m.id }), m.address && m.address !== m.label ? el('span', { class: 'pm-box-addr', text: m.address }) : null);
      side.appendChild(el('div', { class: 'pm-boxwrap' }, head1, badgeRow(m), m.mode_note ? el('div', { class: 'pm-note', text: t(`tab.posta.mode_note.${m.mode_note.replace(/^mail\./, '')}`) }) : null));
      if (cur && s.folders) {
        const ul = el('ul', { class: 'pm-folders' });
        for (const f of s.folders.containers) {
          const on = !s.view && !s.query && f.id === s.container;
          ul.appendChild(el('li', {}, el('button', { type: 'button', class: 'pm-folder' + (on ? ' on' : ''), onclick: () => { dispatch({ type: 'select-container', id: f.id }); loadList(); } },
            el('span', { text: f.role !== 'none' ? t(`tab.posta.role.${f.role}`) : f.name }), f.unread ? el('span', { class: 'pm-count', text: String(f.unread) }) : null)));
        }
        side.appendChild(ul);
        side.appendChild(el('div', { class: 'pm-section', text: t('tab.posta.views') }));
        const vl = el('ul', { class: 'pm-folders' });
        for (const v of M.VIEWS) {
          const info = (s.folders.views || []).find(x => x.id === v.id) || {};
          const ok = M.viewAvailable(m, v.id);
          vl.appendChild(el('li', {}, el('button', { type: 'button', class: 'pm-folder' + (s.view === v.id ? ' on' : ''), disabled: ok ? null : '', title: ok ? null : t('tab.posta.view_needs_index'),
            onclick: () => { dispatch({ type: 'select-view', id: v.id }); loadList(); } },
            el('span', { text: t(`tab.posta.view.${v.id}`) }), info.count ? el('span', { class: 'pm-count', text: String(info.count) }) : null)));
        }
        side.appendChild(vl);
      }
    }
  }

  function listTitle() {
    if (s.query) return t('tab.posta.results');
    if (s.view) return t(`tab.posta.view.${s.view}`);
    const f = s.folders && s.folders.containers.find(x => x.id === s.container);
    return f && f.role !== 'none' ? t(`tab.posta.role.${f.role}`) : (f ? f.name : s.container);
  }

  function renderList() {
    clear(list);
    const b = box();
    list.appendChild(el('div', { class: 'pm-listhead' }, el('span', { class: 'pm-listtitle', text: listTitle() }),
      s.source ? el('span', { class: 'pm-source', text: t(`tab.posta.source.${s.source}`) }) : null,
      el('label', { class: 'pm-check' }, el('input', { type: 'checkbox', checked: s.unread ? '' : null, onchange: e => { dispatch({ type: 'unread', on: e.target.checked }); loadList(); } }), t('tab.posta.unread_only'))));
    if (s.error) list.appendChild(el('div', { class: 'pm-error', role: 'alert', text: t(`tab.posta.error.${s.error}`) }, s.error === 'needs_reauth' && gotoSettings ? el('button', { type: 'button', class: 'btn', onclick: gotoSettings, text: t('tab.posta.open_settings') }) : null));
    if (s.mailboxes && !s.mailboxes.length) list.appendChild(el('div', { class: 'empty', text: t('tab.posta.no_mailbox') }));
    if (s.unavailable) list.appendChild(el('div', { class: 'empty', text: t('tab.posta.view_needs_index') }));
    else if (!s.loading && !s.error && s.mailboxes && s.mailboxes.length && !s.items.length) list.appendChild(el('div', { class: 'empty', text: s.query ? t('tab.posta.no_results') : t('tab.posta.empty') }));
    if (s.status && s.status.state === 'syncing') list.appendChild(el('div', { class: 'pm-note', text: t('tab.posta.first_fill') }));
    const ul = el('ul', { class: 'pm-rows' });
    for (const r of M.groupByThread(s.items)) {
      const on = r.id === s.selected || (s.thread && r.thread_id === (s.thread.messages[0] || {}).thread_id && s.selected === r.id);
      ul.appendChild(el('li', {}, el('button', { type: 'button', class: 'pm-row' + (on ? ' on' : '') + (r.unread ? ' unread' : ''), 'data-id': r.id, 'aria-current': on ? 'true' : null, onclick: () => openThread(r) },
        el('span', { class: 'pm-dot', 'aria-label': r.unread ? t('tab.posta.unread') : null }),
        el('span', { class: 'pm-from', text: M.senderLabel(r) || t('tab.posta.no_sender') }),
        el('span', { class: 'pm-date', text: M.dateLabel(r.date, new Date(), lang) }),
        el('span', { class: 'pm-subject', text: r.subject || t('tab.posta.no_subject') }),
        el('span', { class: 'pm-snippet', text: r.snippet || '' }),
        el('span', { class: 'pm-chips' }, r.has_att ? el('span', { class: 'pm-clip', title: t('tab.posta.has_attachment') }, icon('attach_file')) : null,
          r.triage && r.triage.label && r.triage.label !== 'unknown' && r.triage.label !== 'people' ? el('span', { class: 'pm-chip', text: t(`tab.posta.view.${r.triage.label}`) }) : null,
          r.count > 1 ? el('span', { class: 'pm-chip', text: String(r.count) }) : null))));
    }
    list.appendChild(ul);
    if (s.next) list.appendChild(el('button', { type: 'button', class: 'btn pm-more', disabled: s.loading ? '' : null, onclick: () => loadList(true), text: t('tab.posta.more') }));
    if (b && b.mode === 'live') list.appendChild(el('div', { class: 'pm-note', text: t('tab.posta.live_note') }));
  }

  function linked(text) {
    const wrap = el('div', { class: 'pm-text' });
    for (const seg of M.linkSegments(text)) {
      if (seg.url) wrap.appendChild(el('a', { href: seg.url, target: '_blank', rel: 'noopener noreferrer', title: seg.url, class: 'pm-link' }, seg.label));
      else wrap.appendChild(doc.createTextNode(seg.text));
    }
    return wrap;
  }

  function attachmentRow(m, a) {
    const risky = M.isRisky(a.name);
    const dl = el('a', { class: 'btn pm-att-btn', href: attachmentUrl(s.mailbox, m.id, a.id, 'download'), download: '', rel: 'noopener noreferrer',
      onclick: e => { if (risky) { if (!win.confirm(t('tab.posta.risky_confirm', { name: a.name }))) { e.preventDefault(); return; } e.currentTarget.setAttribute('href', attachmentUrl(s.mailbox, m.id, a.id, 'download', { confirm: true })); } } }, icon('download'), t('tab.posta.download'));
    return el('li', { class: 'pm-att' }, icon('attach_file'), el('span', { class: 'pm-att-name', text: a.name }), el('span', { class: 'pm-att-size', text: M.sizeLabel(a.size) }),
      M.previewable(a) ? el('a', { class: 'btn pm-att-btn', href: attachmentUrl(s.mailbox, m.id, a.id, 'preview'), target: '_blank', rel: 'noopener noreferrer' }, icon('open_in_new'), t('tab.posta.preview')) : null, dl,
      risky ? el('span', { class: 'pm-chip pm-chip--warn', text: t('tab.posta.risky') }) : null);
  }

  function messageView(m, last) {
    const open = last || s.openIds.includes(m.id) || typeof m.text === 'string';
    const h = el('button', { type: 'button', class: 'pm-mhead', 'aria-expanded': open ? 'true' : 'false', onclick: () => { if (!open || m.text === null) expand(m); } },
      el('span', { class: 'pm-mfrom', text: M.senderLabel(m) }), el('span', { class: 'pm-mdate', text: M.dateLabel(m.date, new Date(), lang) }),
      !open ? el('span', { class: 'pm-msnip', text: m.snippet || '' }) : null);
    const wrap = el('article', { class: 'pm-msg' + (open ? ' open' : ''), 'data-id': m.id }, h);
    if (!open || typeof m.text !== 'string') return wrap;
    const to = (m.to || []).join(', ');
    wrap.appendChild(el('div', { class: 'pm-mmeta' }, t('tab.posta.to', { to: to || '—' }) + ((m.cc || []).length ? ` · Cc: ${m.cc.join(', ')}` : '')));
    if (htmlOn.has(m.id)) {
      wrap.appendChild(el('iframe', { class: 'pm-frame', sandbox: '', src: htmlUrl(s.mailbox, m.id), referrerpolicy: 'no-referrer', title: t('tab.posta.formatted_title'), loading: 'lazy' }));
    } else wrap.appendChild(linked(m.text));
    const tools = el('div', { class: 'pm-mtools' });
    if (m.has_html) tools.appendChild(el('button', { type: 'button', class: 'btn', onclick: () => toggleHtml(m), text: htmlOn.has(m.id) ? t('tab.posta.show_clean') : t('tab.posta.show_original') }));
    if (M.hasQuoteNote(m.text)) tools.appendChild(el('button', { type: 'button', class: 'btn', onclick: () => showQuotes(m), text: t('tab.posta.show_quoted') }));
    if (m.links_changed) tools.appendChild(el('span', { class: 'pm-note', text: t('tab.posta.links_changed', { n: m.links_changed }) }));
    if (tools.firstChild) wrap.appendChild(tools);
    if ((m.attachments || []).length) wrap.appendChild(el('ul', { class: 'pm-atts', 'aria-label': t('tab.posta.attachments') }, m.attachments.map(a => attachmentRow(m, a))));
    return wrap;
  }

  function renderThread() {
    clear(pane);
    pane.appendChild(el('div', { class: 'pm-thead' }, el('button', { type: 'button', class: 'btn pm-iconbtn pm-back', title: t('tab.posta.back'), 'aria-label': t('tab.posta.back'), onclick: () => dispatch({ type: 'back' }) }, icon('arrow_back')),
      el('span', { class: 'pm-ttitle', text: s.thread && s.thread.messages.length ? (s.thread.messages[s.thread.messages.length - 1].subject || t('tab.posta.no_subject')) : '' })));
    if (!s.selected) {
      for (const x of org.notice()) pane.appendChild(x);
      const cmp = org.composer();
      pane.appendChild(cmp || el('div', { class: 'empty', text: t('tab.posta.pick') }));
      return;
    }
    if (!s.thread) { pane.appendChild(el('div', { class: 'empty' }, el('div', { class: 'spinner' }))); return; }
    if (s.thread.truncated) pane.appendChild(el('div', { class: 'pm-note', text: t('tab.posta.thread_truncated') }));
    const n = s.thread.messages.length;
    const lastMsg = n ? s.thread.messages[n - 1] : null;
    if (lastMsg && box() && box().supported && box().owner_kind !== 'agent') {
      pane.appendChild(org.toolbar(lastMsg));
      const ta = org.threadAssist(lastMsg);
      if (ta) pane.appendChild(ta);
    }
    for (const x of org.notice()) pane.appendChild(x);
    s.thread.messages.forEach((m, i) => pane.appendChild(messageView(m, i === n - 1)));
    const cmp = org.composer();
    if (cmp) pane.appendChild(cmp);
  }

  function renderHead() {
    const st = s.status;
    syncText.textContent = !st ? '' : st.state === 'syncing' ? t('tab.posta.syncing') : st.state === 'error' ? t(`tab.posta.error.${errCode(st.error)}`) : st.last_sync ? t('tab.posta.synced') : '';
  }
  const errCode = c => (['needs_reauth', 'rate_limited', 'login_failed', 'unreachable', 'store_unavailable'].includes(String(c || '').replace('mail.', '')) ? String(c).replace('mail.', '') : 'generic');

  function render() {
    if (destroyed) return;
    page.setAttribute('data-pane', s.pane);
    page.setAttribute('data-screen', screen);
    const b = box();
    const usable = !!(b && b.supported && b.owner_kind !== 'agent');
    for (const x of [composeBtn, copyBtn, rulesBtn]) x.className = 'btn pm-iconbtn' + (usable ? '' : ' pm-off');
    agentsBtn.className = 'btn pm-iconbtn' + (agentsOn ? '' : ' pm-off');
    renderHead(); renderSide(); renderList(); renderThread();
  }

  // ── the screens of slices 2-5: the copy of the mailbox and the rules (js/mail/copy-ui.js, rules-ui.js) ──────────────
  async function setScreen(next) {
    if (sub) { sub.destroy(); sub = null; }
    screen = next;
    h.clear(screenRoot);
    if (next !== 'mail' && (box() || next === 'agents')) {
      const mod = next === 'copy' ? await import('./copy-ui.js') : next === 'rules' ? await import('./rules-ui.js') : await import('./agents-ui.js');
      if (destroyed || screen !== next) return;
      const deps = { client, t, lang, doc, win, box: box(), onChange: () => loadMailboxes() };
      sub = next === 'copy' ? mod.mountCopy(screenRoot, deps) : next === 'rules' ? mod.mountRules(screenRoot, deps) : mod.mountAgents(screenRoot, deps);
    }
    render();
  }
  /** A person with an agent mailbox and no mailbox of their own lands on the agents, not on an empty list. */
  function openAgentsIfOnlyThat() {
    if (agentsOn && screen === 'mail' && s.mailboxes && !s.mailboxes.length) setScreen('agents');
  }
  async function refreshThread() {
    if (!s.selected || !s.thread) return;
    const first = s.thread.messages[0] || {};
    const d = await guard(() => client.thread(s.mailbox, first.thread_id || s.selected));
    if (d) { s = M.reduce(s, { type: 'thread', forId: s.selected, thread: d }); render(); }
  }

  // ── actions ───────────────────────────────────────────────────────────────
  async function guard(fn) {
    try { return await fn(); } catch (e) { if (!destroyed && !(e && e.name === 'AbortError')) { s = M.reduce(s, { type: 'error', error: errKey(e) }); render(); } return null; }
  }
  async function loadMailboxes() {
    const d = await guard(() => client.mailboxes());
    if (!d) return;
    s = M.reduce(s, { type: 'mailboxes', mailboxes: d.mailboxes });
    render();
    openAgentsIfOnlyThat();
    if (s.mailbox) { loadFolders(); loadList(); }
  }
  async function loadFolders() {
    const my = s.mailbox;
    if (!box() || !box().supported) return;
    const f = await guard(() => client.folders(my));
    if (f && my === s.mailbox) dispatch({ type: 'folders', folders: f });
  }
  async function loadList(append = false) {
    const b = box();
    if (!b) return;
    if (!b.supported) { s = M.reduce(s, { type: 'error', error: 'unsupported' }); render(); return; }
    const my = ++gen;
    s = M.reduce(s, { type: 'loading' });
    render();
    const d = await guard(() => client.messages(s.mailbox, M.listParams(s, append ? s.next : null)));
    if (!d || my !== gen) return;
    s = M.reduce(s, { type: 'list', items: d.items, next: d.next_cursor, source: d.source, unavailable: d.unavailable, status: d.status, append });
    render();
    if (d.status && d.status.state === 'syncing') setTimeout(() => { if (!destroyed) poll(); }, 3000);
  }
  function selectMailbox(id) { if (screen !== 'mail') setScreen('mail'); dispatch({ type: 'select-mailbox', id }); search.value = ''; loadFolders(); loadList(); }
  async function openThread(r) {
    dispatch({ type: 'open', id: r.id });
    const my = r.id;
    const d = await guard(() => client.thread(s.mailbox, r.thread_id || r.id));
    if (d) { s = M.reduce(s, { type: 'thread', forId: my, thread: d }); render(); }
  }
  async function expand(m) {
    dispatch({ type: 'expand', id: m.id });
    const d = await guard(() => client.message(s.mailbox, m.id));
    if (d) dispatch({ type: 'message-text', message: d });
  }
  async function showQuotes(m) {
    const d = await guard(() => client.message(s.mailbox, m.id, { quotes: true }));
    if (d) dispatch({ type: 'message-text', message: d });
  }
  function toggleHtml(m) {
    if (htmlOn.has(m.id)) htmlOn.delete(m.id); else htmlOn.add(m.id);
    render();
  }
  async function doSync() {
    if (!s.mailbox) return;
    const d = await guard(() => client.sync(s.mailbox));
    if (d) { s = M.reduce(s, { type: 'changes', cursor: d.status.version || 0, status: d.status }); loadFolders(); loadList(); }
  }
  async function poll() {
    if (destroyed || doc.hidden || !s.mailbox || !box() || !box().supported) return;
    const d = await guard(() => client.changes(s.mailbox, s.changes));
    if (!d) return;
    const moved = d.changed && s.changes !== 0;
    s = M.reduce(s, { type: 'changes', cursor: d.cursor, status: d.status });
    renderHead();                         // not the panes: a reload would reset the open message and its frame
    if (moved) { loadFolders(); loadList(); }
  }

  // ── keyboard ──────────────────────────────────────────────────────────────
  function onKey(e) {
    const r = keyAction(e, seq);
    seq = r.seq;
    if (!r.action) return;
    const rows = M.groupByThread(s.items);
    if (r.action === 'next' || r.action === 'prev') {
      const i = M.step(rows, s.selected, r.action === 'next' ? 1 : -1);
      if (i >= 0) { e.preventDefault(); openThread(rows[i]); }
    } else if (r.action === 'open') { const row = rows.find(x => x.id === s.selected) || rows[0]; if (row) openThread(row); }
    else if (r.action === 'back') { if (helpOpen) toggleHelp(); else dispatch({ type: 'back' }); }
    else if (r.action === 'list') dispatch({ type: 'pane', pane: 'list' });
    else if (r.action === 'search') { e.preventDefault(); search.focus(); }
    else if (r.action === 'inbox') { dispatch({ type: 'select-container', id: 'INBOX' }); loadList(); }
    else if (r.action === 'help') toggleHelp();
  }
  let helpEl = null;
  function toggleHelp() {
    helpOpen = !helpOpen;
    if (helpEl) { helpEl.remove(); helpEl = null; }
    if (helpOpen) {
      helpEl = el('div', { class: 'pm-help', role: 'dialog', 'aria-label': t('tab.posta.shortcuts') }, el('h3', { text: t('tab.posta.shortcuts') }),
        el('dl', {}, SHORTCUTS.flatMap(x => [el('dt', { text: x.keys }), el('dd', { text: t(`tab.posta.sc.${x.action}`) })])));
      page.appendChild(helpEl);
    }
  }
  doc.addEventListener('keydown', onKey);
  timer = win.setInterval(poll, POLL_MS);
  const onVis = () => { if (!doc.hidden) poll(); };
  doc.addEventListener('visibilitychange', onVis);

  render();
  loadMailboxes();
  Promise.resolve().then(() => client.agents()).then(() => { agentsOn = true; render(); openAgentsIfOnlyThat(); }).catch(() => { /* 404 mail.no_agents: this person has no agent mailbox, the screen stays out of the way */ });
  return {
    refresh: () => loadMailboxes(),
    destroy() { destroyed = true; if (sub) sub.destroy(); win.clearInterval(timer); doc.removeEventListener('keydown', onKey); doc.removeEventListener('visibilitychange', onVis); },
    get state() { return s; },
  };
}
