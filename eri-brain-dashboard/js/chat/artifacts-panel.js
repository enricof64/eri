// SPDX-License-Identifier: MPL-2.0
/**
 * Artifacts panel of the web chat (SPEC §18.4): cards in the messages, a
 * resizable panel on the right with one tab per artifact, version switcher,
 * preview/code, copy, download, full screen. State and pure helpers live in
 * artifacts.js (unit-tested); this module only builds DOM and talks to the API.
 *
 * The preview frame: see the SECURITY note in artifacts.js. It is created with
 * the DOM API (never through an HTML string), always with IFRAME_SANDBOX, and
 * replaced by a notice if the artifact navigates the frame away from the
 * viewer document (a second `load`): the only exit a sandboxed page still has.
 */
import {
  ICONS, IFRAME_SANDBOX, BINARY_TYPES, typeLabel, sourceLang, messageRefs, cleanRef,
  renderUrl, downloadUrl, contentPath, clampWidth, fileCard, previewUrl, fmtSize,
} from './artifacts.js';
import { codeBlockHtml } from './markdown.js';
import { createArtifactShare } from './artifact-share.js';
import { offered as shareOffered } from './artifact-share-model.js';
import { listenMapTiles, tileFetcher } from './map-tiles-channel.js';
import { listenCardFrames, followupsOf, actionsOf, createFrameRegistry, createLimiter } from './card-channel.js';
import {
  splitRefs, inlineCardsHtml, clampHeight, cardText, INLINE_START_H, INLINE_MAX_H, SIZE_TIMEOUT_MS,
} from './inline-cards.js';

const WIDTH_KEY = 'sb-chat-art-w';

/**
 * @param {object} o
 * @param {import('./artifacts.js').ArtifactPanelState} o.state  survives tab switches
 * @param {HTMLElement} o.chat   the `.chat` grid (gets data-artifacts / --art-w)
 * @param {HTMLElement} o.host   the `<aside class="chat-art">`
 * @param {Function} o.assist    JSON client of brain-assist (js/chat/client.js)
 * @param {string} o.base        `/assist`
 * @param {Function} o.t         i18n
 * @param {Function} o.escHtml
 * @param {Function} o.toast
 * @param {Function} o.copyText
 * @param {() => string} o.lang
 * @param {(text: string) => void} [o.onFollowup]  a tapped follow-up of an OpenUI
 *   card (#354), already validated by card-channel.js: sent as the user's message
 * @param {(a: {id: string, version: number, action: string, form: object}) => void} [o.onCardAction]
 *   a tapped action of a card: only ever a request to the server (an approval)
 * @param {Function} [o.modal]  the page's modal helper: with it, «Condividi con link» (ERI Share) is offered when the server says so
 * @param {() => boolean} [o.canSendToCode]  ERI Code is offered to this person (SPEC §145)
 * @param {(a: {id: string, version: number, title: string}) => void} [o.onSendToCode]
 *   «Manda a ERI Code»: a new ERI Code session on the chat's project that reads this artifact
 *
 * `ui` cards (#354) are drawn INSIDE their message (`cardsHtml` gives the
 * slots, `mountInline` fills the visible ones with a frame, lazily); every
 * other type keeps its chip. «Apri a tutto schermo» opens the panel full.
 */
export function createArtifactPanel(o) {
  const { state, chat, host, assist, base, t, escHtml, toast, copyText } = o;
  const cache = new Map();          // `${id}@${v}` → {content, filename, mime}
  let listLoaded = null;            // conversation id whose list was fetched
  let frameLoads = 0;
  let shownFrame = null;            // {frame, type, id, version} of the preview now
  const inlineFrames = createFrameRegistry();   // the cards inside the messages
  const heights = new Map();        // `${id}@${v}` → last height of its inline card
  const watched = new Set();        // inline slots waiting to scroll into view
  const limiter = createLimiter();  // one budget for every card frame of the page
  const share = o.modal ? createArtifactShare({ assist, t, escHtml, toast, copyText, modal: o.modal }) : null;
  let shareCfg = null;              // what the server says about public links (asked once the panel opens)

  const theme = () => (document.documentElement.dataset.theme === 'light' ? 'light' : 'dark');
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  };
  // a card image that fails to load (no preview for this file) leaves the extension badge showing
  chat.addEventListener('error', e => {
    const img = e.target;
    if (img && img.dataset && img.dataset.artThumb !== undefined) img.remove();
  }, true);
  const w = Number(store.get(WIDTH_KEY));
  if (w > 0) chat.style.setProperty('--art-w', w + 'px');

  // ── data ─────────────────────────────────────────────────────────────────
  async function loadList(force = false) {
    const cid = state.conversationId;
    if (!cid || (!force && listLoaded === cid)) return;
    listLoaded = cid;
    try {
      const d = await assist(`/v1/history/conversations/${encodeURIComponent(cid)}/artifacts`);
      if (state.conversationId !== cid) return;
      state.load(d.artifacts);
      render();
    } catch { listLoaded = null; }
  }

  async function content(id, v) {
    const k = id + '@' + v;
    if (!cache.has(k)) cache.set(k, await assist(contentPath(id, v)));
    return cache.get(k);
  }

  // ── public API ───────────────────────────────────────────────────────────
  function setConversation(cid) {
    if ((cid || null) !== state.conversationId) {
      state.setConversation(cid);
      listLoaded = null;
    }
    render();
  }

  /** Refs found in the conversation's messages (history page). */
  function learn(messages) {
    let n = 0;
    for (const m of messages || []) for (const r of messageRefs(m)) { state.add(r); n++; }
    if (n && state.conversationId) loadList();
    render();
  }

  /** Live `artifact` event: open (or follow) it. */
  function onEvent(ref) {
    const r = cleanRef(ref);
    if (!r) return;
    if (!state.conversationId && ref.conversation_id) state.setConversation(String(ref.conversation_id));
    cache.delete(r.id + '@' + r.version);
    if (state.follow(r)) state.mode = 'preview';
    render();
    if (state.conversationId) loadList(true);
  }

  /**
   * Under an answer: its `ui` cards inline, a chip for every other artifact.
   * `pending`: a card is still being written (the live turn).
   */
  function cardsHtml(refs, { pending = false } = {}) {
    const { inline, chips } = splitRefs(refs);
    return inlineCardsHtml(inline, { t, escHtml, theme: theme(), lang: o.lang(), pending,
      title: r => typeLabel(r.type, t) }) + chipsHtml(chips);
  }

  /** SPEC §867: a file handed over by `send_file`: icon or card image, name, size, Preview and Download. */
  function fileChipHtml(f) {
    const dl = t('tab.chat.artifacts.download');
    const thumb = f.thumb
      ? '<img class="art-file-img" data-art-thumb alt="" loading="lazy" decoding="async" src="'
        + escHtml(previewUrl(base, f.id, f.version, 'thumb')) + '">' : '';
    return '<div class="art-file" data-art-file="' + escHtml(f.kind) + '">'
      + '<button type="button" class="art-file-main" data-art-open="' + escHtml(f.id) + '" data-art-ver="'
      + escHtml(String(f.version)) + '" title="' + escHtml(t('tab.chat.artifacts.preview')) + '">'
      + '<span class="art-file-thumb"><span class="art-file-ext" aria-hidden="true">' + escHtml(f.ext) + '</span>' + thumb + '</span>'
      + '<span class="art-card-main"><span class="art-card-title">' + escHtml(f.name) + '</span>'
      + '<span class="art-card-meta">' + escHtml([f.ext, f.size].filter(Boolean).join(' · ')) + '</span></span></button>'
      + '<button type="button" class="art-file-dl" data-art-dl="' + escHtml(f.id) + '" data-art-ver="' + escHtml(String(f.version))
      + '" aria-label="' + escHtml(dl + ': ' + f.name) + '" title="' + escHtml(dl) + '"><span aria-hidden="true">⇩</span> '
      + escHtml(dl) + '</button></div>';
  }

  function chipsHtml(list) {
    if (!list.length) return '';
    const files = list.map(r => fileCard(r, fmtSize));
    return '<div class="art-cards">' + list.map((r, i) => files[i] ? fileChipHtml(files[i]) : '<button type="button" class="art-card" data-art-open="'
      + escHtml(r.id) + '" data-art-ver="' + escHtml(String(r.version)) + '">'
      + '<span class="art-card-icon" aria-hidden="true">' + escHtml(ICONS[r.type] || '◻') + '</span>'
      + '<span class="art-card-main"><span class="art-card-title">' + escHtml(r.title || typeLabel(r.type, t))
      + '</span><span class="art-card-meta">' + escHtml(typeLabel(r.type, t) + ' · '
        + t('tab.chat.artifacts.version', { n: r.version })) + '</span></span>'
      + '<span class="art-card-open">' + escHtml(t('tab.chat.artifacts.open')) + '</span></button>').join('')
      + '</div>';
  }

  /** Header button of the conversation (only when it has artifacts). */
  function headButtonHtml() {
    const n = state.order.length;
    if (!n) return '';
    const label = t('tab.chat.artifacts.title') + ' (' + n + ')';
    return `<button type="button" class="chat-icon" data-art-act="toggle" aria-pressed="${String(state.open)}"
      aria-label="${escHtml(label)}" title="${escHtml(label)}">◫</button>`;
  }

  /** Delegated click from the chat; true when handled. */
  function startDownload(id, version) {
    const link = document.createElement('a');
    link.href = downloadUrl(base, id, version);
    link.rel = 'noopener';
    link.download = '';
    document.body.appendChild(link); link.click(); link.remove();
  }

  function handleClick(x) {
    const dl = x.closest('[data-art-dl]');
    if (dl) { startDownload(dl.dataset.artDl, Number(dl.dataset.artVer)); return true; }
    const card = x.closest('[data-art-open]');
    if (card) {
      const id = card.dataset.artOpen;
      if (!state.items.has(id)) {
        state.add({ id, version: Number(card.dataset.artVer), type: card.dataset.artFull ? 'ui' : 'code' });
      }
      state.show(id, Number(card.dataset.artVer));
      state.mode = 'preview';
      // «Apri a tutto schermo» of an inline card
      if (card.dataset.artFull) state.full = true;
      render();
      loadList();
      return true;
    }
    const tab = x.closest('[data-art-tab]');
    if (tab) { state.show(tab.dataset.artTab); render(); return true; }
    const a = x.closest('[data-art-act]')?.dataset.artAct;
    if (!a) return false;
    const c = state.current();
    switch (a) {
      case 'toggle':
        if (state.open) state.close();
        else if (!state.show(state.active || state.order[state.order.length - 1])) return true;
        render(); loadList(); break;
      case 'close': state.close(); render(); break;
      case 'full': state.full = !state.full; render(); break;
      case 'preview': state.mode = 'preview'; render(); break;
      case 'code': state.mode = 'code'; render(); break;
      case 'prev': if (state.step(-1)) render(); break;
      case 'next': if (state.step(1)) render(); break;
      case 'copy':
        if (c) content(c.id, c.version).then(d => copyText(d.content || ''))
          .catch(() => toast(t('tab.chat.artifacts.load_error')));
        break;
      case 'share-link':
        if (c && share) share.open({ id: c.id, version: c.version, title: c.title || '', type: c.type });
        break;
      case 'to-code':
        if (c && o.onSendToCode) o.onSendToCode({ id: c.id, version: c.version, title: c.title || '' });
        break;
      case 'download':
        if (c) startDownload(c.id, c.version);
        break;
      default: return false;
    }
    return true;
  }

  // ── rendering ────────────────────────────────────────────────────────────
  function render() {
    if (!host.isConnected) return;
    const open = state.open && !!state.current();
    chat.dataset.artifacts = open ? 'open' : 'closed';
    host.hidden = !open;
    host.classList.toggle('art--full', open && state.full);
    shownFrame = null;
    if (!open) { host.innerHTML = ''; frameLoads = 0; return; }
    const c = state.current();
    if (share && shareCfg === null) { shareCfg = false; share.config().then(x => { shareCfg = x; render(); }); }
    const vs = state.versionsOf(c.id);
    const i = vs.indexOf(c.version);
    const btn = (a, icon, label, disabled = false) => '<button type="button" class="chat-icon" data-art-act="'
      + escHtml(a) + '" aria-label="' + escHtml(label) + '" title="' + escHtml(label) + '"'
      + (disabled ? ' disabled' : '') + '>' + escHtml(icon) + '</button>';
    const tabs = state.tabs().map(it => '<button type="button" role="tab" class="art-tab'
      + (it.id === c.id ? ' active' : '') + '" aria-selected="' + (it.id === c.id) + '" data-art-tab="'
      + escHtml(it.id) + '" title="' + escHtml(it.title) + '"><span aria-hidden="true">'
      + escHtml(ICONS[it.type] || '◻') + '</span><span class="art-tab-name">'
      + escHtml(it.title || typeLabel(it.type, t)) + '</span></button>').join('');
    const options = vs.map(v => '<option value="' + escHtml(String(v)) + '"' + (v === c.version ? ' selected' : '')
      + '>' + escHtml(t('tab.chat.artifacts.version', { n: v })) + '</option>').join('');
    const seg = (mode, label) => '<button type="button" class="chat-seg-btn' + (state.mode === mode ? ' active' : '')
      + '" data-art-act="' + mode + '" aria-pressed="' + (state.mode === mode) + '">' + escHtml(label) + '</button>';
    const typeLine = typeLabel(c.type, t) + (c.type === 'code' && c.language ? ' · ' + c.language : '');
    // SPEC §81: a converted PDF has no source to show or copy, only Download
    const binary = BINARY_TYPES.includes(c.type);
    host.innerHTML = '<div class="art-resize" role="separator" aria-orientation="vertical" tabindex="0" aria-label="'
      + escHtml(t('tab.chat.artifacts.resize')) + '"></div>'
      + '<header class="art-head"><div class="art-tabs" role="tablist" aria-label="'
      + escHtml(t('tab.chat.artifacts.title')) + '">' + tabs + '</div>'
      + btn('full', state.full ? '⤡' : '⤢', t(state.full ? 'tab.chat.artifacts.exit_full' : 'tab.chat.artifacts.full'))
      + btn('close', '✕', t('common.close')) + '</header>'
      + '<div class="art-bar"><div class="art-name"><strong>' + escHtml(c.title || typeLabel(c.type, t))
      + '</strong><span class="art-type">' + escHtml(typeLine) + '</span></div>'
      + '<div class="art-ver" role="group" aria-label="' + escHtml(t('tab.chat.artifacts.versions')) + '">'
      + btn('prev', '‹', t('tab.chat.artifacts.prev'), i <= 0)
      + '<select class="art-ver-select" aria-label="' + escHtml(t('tab.chat.artifacts.versions')) + '">' + options + '</select>'
      + btn('next', '›', t('tab.chat.artifacts.next'), i >= vs.length - 1) + '</div>'
      + (binary ? '' : '<div class="chat-seg art-mode" role="group">' + seg('preview', t('tab.chat.artifacts.preview'))
      + seg('code', t('tab.chat.artifacts.code')) + '</div>')
      + '<div class="art-actions">' + (binary ? '' : btn('copy', '⧉', t('common.copy')))
      + btn('download', '⇩', t('tab.chat.artifacts.download'))
      // hidden unless the server says links are on and this person may make them (the reason for a hidden action is for a settings page)
      + (share && shareOffered(shareCfg, c) ? btn('share-link', '🔗', t('tab.chat.artifacts.share_action')) : '')
      + (o.onSendToCode && (!o.canSendToCode || o.canSendToCode()) ? btn('to-code', '⌨', t('tab.chat.artifacts.to_code')) : '')
      + '</div></div>'
      + '<div class="art-body"></div>';
    const body = host.querySelector('.art-body');
    if (state.mode === 'preview' || binary) mountFrame(body, c);
    else mountSource(body, c);
  }

  function mountFrame(body, c) {
    frameLoads = 0;
    const f = document.createElement('iframe');
    f.className = 'art-frame';
    f.setAttribute('sandbox', IFRAME_SANDBOX);
    f.setAttribute('referrerpolicy', 'no-referrer');
    f.setAttribute('title', c.title || typeLabel(c.type, t));
    f.setAttribute('allow', '');
    f.addEventListener('load', () => {
      frameLoads += 1;
      // A second load = the artifact navigated its own frame somewhere else.
      if (frameLoads > 1 && f.isConnected) {
        f.remove();
        shownFrame = null;
        body.innerHTML = `<div class="art-note" role="alert">${escHtml(t('tab.chat.artifacts.navigated'))}</div>`;
      }
    });
    f.src = renderUrl(base, c.id, c.version, { theme: theme(), lang: o.lang() });
    body.appendChild(f);
    shownFrame = { frame: f, type: c.type, id: c.id, version: c.version };
  }

  function mountSource(body, c) {
    body.innerHTML = `<div class="art-note">${escHtml(t('tab.chat.loading'))}</div>`;
    const want = c.id + '@' + c.version;
    content(c.id, c.version).then(d => {
      const cur = state.current();
      if (!cur || cur.id + '@' + cur.version !== want || state.mode !== 'code') return;
      body.innerHTML = '<div class="art-src chat-md">'
        + codeBlockHtml(d.content || '', sourceLang(c.type, c.language), { copy: t('common.copy') }) + '</div>';
    }).catch(() => {
      body.innerHTML = `<div class="art-note" role="alert">${escHtml(t('tab.chat.artifacts.load_error'))}</div>`;
    });
  }

  // ── cards inside the messages (#354) ─────────────────────────────────────
  const seen = typeof IntersectionObserver === 'function'
    ? new IntersectionObserver(entries => {
      for (const e of entries) {
        if (!e.isIntersecting) continue;
        seen.unobserve(e.target); watched.delete(e.target);
        loadInline(e.target);
      }
    }, { rootMargin: '240px 0px' })
    : null;

  /** Give the inline card slots under `root` a frame, once each is (nearly) on screen. */
  function mountInline(root) {
    for (const s of watched) if (!s.isConnected) { seen?.unobserve(s); watched.delete(s); }
    for (const slot of root.querySelectorAll('.art-inline[data-art-inline]:not([data-mounted])')) {
      slot.dataset.mounted = '1';
      const h = heights.get(slot.dataset.artInline + '@' + slot.dataset.artVer);
      slot.querySelector('.art-inline-body').style.height = (h || INLINE_START_H) + 'px';
      if (seen) { seen.observe(slot); watched.add(slot); } else loadInline(slot);
    }
  }

  function loadInline(slot) {
    if (!slot.isConnected || slot.querySelector('iframe')) return;
    const id = slot.dataset.artInline;
    const version = Number(slot.dataset.artVer);
    const body = slot.querySelector('.art-inline-body');
    let loads = 0;
    const f = document.createElement('iframe');
    f.className = 'art-inline-frame';
    f.setAttribute('sandbox', IFRAME_SANDBOX);
    f.setAttribute('referrerpolicy', 'no-referrer');
    f.setAttribute('title', slot.dataset.artTitle || typeLabel('ui', t));
    f.setAttribute('allow', '');
    f.addEventListener('load', () => {
      loads += 1;
      // a second load = the page navigated its own frame somewhere else
      if (loads > 1 && f.isConnected) inlineFallback(slot, id, version, true);
    });
    f.src = renderUrl(base, id, version, { theme: slot.dataset.artTheme || theme(), lang: slot.dataset.artLang || o.lang() });
    body.appendChild(f);
    inlineFrames.add(f, { id, version });
    setTimeout(() => {
      if (f.isConnected && !slot.classList.contains('art-inline--ready')) inlineFallback(slot, id, version, false);
    }, SIZE_TIMEOUT_MS);
  }

  /** The card's own plain-text answer instead of the frame (or why not). */
  function inlineFallback(slot, id, version, navigated) {
    const body = slot.querySelector('.art-inline-body');
    if (!body) return;
    slot.classList.add('art-inline--ready', 'art-inline--text');
    body.removeAttribute('aria-busy');
    body.style.height = '';
    if (navigated) {
      body.innerHTML = '<p class="art-inline-text" role="alert">' + escHtml(t('tab.chat.artifacts.navigated')) + '</p>';
      return;
    }
    body.innerHTML = '<p class="art-inline-text">' + escHtml(t('tab.chat.loading')) + '</p>';
    content(id, version).then(d => cardText(d.content)).catch(() => '').then(text => {
      if (!body.isConnected) return;
      body.innerHTML = '<p class="art-inline-text">' + escHtml(text || t('tab.chat.artifacts.load_error')) + '</p>';
    });
  }

  /** A card reported its height: size its frame (capped), keep the chat's bottom in view. */
  function sizeInline(h, at) {
    // capped at 900 px and at most ~85% of the window: a taller card scrolls inside its frame
    const px = clampHeight(h, Math.max(360, Math.min(INLINE_MAX_H, Math.round(window.innerHeight * 0.85))));
    const slot = at.frame.closest('.art-inline');
    const body = slot && slot.querySelector('.art-inline-body');
    if (!px || !body || slot.classList.contains('art-inline--text')) return;
    const log = slot.closest('.chat-log');
    const near = log && log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    heights.set(at.id + '@' + at.version, px);
    body.style.height = px + 'px';
    if (!slot.classList.contains('art-inline--ready')) {
      slot.classList.add('art-inline--ready');
      body.removeAttribute('aria-busy');
    }
    if (near) log.scrollTop = log.scrollHeight;
  }

  // ── events inside the panel ──────────────────────────────────────────────
  host.addEventListener('change', e => {
    if (e.target.matches('.art-ver-select') && state.setVersion(e.target.value)) render();
  });
  host.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (state.full) state.full = false; else state.close();
      render();
    } else if (e.target.matches('.art-resize') && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
      e.preventDefault();
      resizeTo(host.getBoundingClientRect().width + (e.key === 'ArrowLeft' ? 32 : -32));
    }
  });
  function resizeTo(px) {
    const v = clampWidth(px, chat.getBoundingClientRect().width);
    chat.style.setProperty('--art-w', v + 'px');
    store.set(WIDTH_KEY, String(v));
  }
  host.addEventListener('pointerdown', e => {
    if (!e.target.matches('.art-resize')) return;
    e.preventDefault();
    const right = chat.getBoundingClientRect().right;
    host.classList.add('art--drag');          // the frame must not swallow the pointer
    const move = ev => resizeTo(right - ev.clientX);
    const up = () => {
      host.classList.remove('art--drag');
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  });
  host.addEventListener('click', e => { if (handleClick(e.target)) e.stopPropagation(); });
  // OpenUI cards (#354): a tapped follow-up, checked by card-channel.js
  // against THIS frame, its opaque origin and the card's frozen follow-ups.
  const cardLists = (id, version) => () => content(id, version)
    .then(d => ({ followups: followupsOf(d.content), actions: actionsOf(d.content) }));
  const onCardMessage = (m, at) => {
    if (m.type === 'followup' && o.onFollowup) o.onFollowup(m.text);
    else if (m.type === 'action' && o.onCardAction) o.onCardAction({ ...at, action: m.id, form: m.form });
  };
  // The cards inside the messages: each frame is checked against ITS card
  // (registered with its artifact id and version when it was created).
  listenCardFrames({
    current: source => {
      const e = inlineFrames.lookup(source);
      return e ? { ...e, card: cardLists(e.id, e.version) } : null;
    },
    onSize: sizeInline,
    onMessage: onCardMessage,
    limiter,
  });
  // The tiles of a map artifact (V2-M3): the frame asks, this page fetches (map-tiles-channel.js).
  listenMapTiles({
    current: () => (shownFrame && shownFrame.frame.isConnected ? shownFrame : null),
    fetchTile: tileFetcher(base),
  });
  if (o.onFollowup || o.onCardAction) {
    listenCardFrames({
      limiter,
      current: () => shownFrame && shownFrame.frame.isConnected ? {
        ...shownFrame,
        card: cardLists(shownFrame.id, shownFrame.version),
      } : null,
      onMessage: onCardMessage,
    });
  }

  return { setConversation, learn, onEvent, cardsHtml, headButtonHtml, handleClick, render, loadList, mountInline };
}
