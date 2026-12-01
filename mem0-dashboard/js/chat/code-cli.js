// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Code: the sessions of the `eri` CLI mirrored read-only (SPEC §253).
 * Pure helpers (rows and a transcript as HTML); the page is wired in code-ui.js.
 * Every string from the server goes through `esc` and is shown as text.
 */

/** A list row of the CLI kind: `origin === 'cli'`. */
export const isCli = s => !!s && s.origin === 'cli';

/**
 * QuERI next to a mirrored terminal session (SPEC §481): the small duck of ERI Code, with its label and tooltip
 * «ERI CLI · <machine>». `svg` is `queriSvg()` (the one QuERI of the dashboard, never a second copy); the machine
 * is the server's text and goes through `escHtml`.
 */
export function cliBadge(s, t, escHtml, svg) {
  const label = s && s.machine ? t('tab.chat.code.cli.badge', { machine: s.machine }) : t('tab.chat.code.cli.badge_nomachine');
  return `<span class="code-cli-badge" role="img" aria-label="${escHtml(label)}" title="${escHtml(label)}">` + svg + '</span>';
}

/** The meta line of a CLI card: folder, machine, when. */
export function cliMeta(s, t, ago) {
  return [s.path, s.machine ? t('tab.chat.code.cli.machine', { machine: s.machine }) : '', ago].filter(Boolean).join(' · ');
}

/** A transcript from `GET /v1/code/cli/sessions/{id}/events`: one block per event. */
export function transcriptHtml(events, t, escHtml) {
  const esc = escHtml;
  if (!events.length) return `<p class="code-muted">${escHtml(t('tab.chat.code.cli.empty'))}</p>`;
  return '<div class="code-cli-log">' + events.map(e => {
    const b = e.body || {};
    if (e.kind === 'message') {
      return `<div class="code-cli-ev code-cli-ev--${escHtml(b.role === 'user' ? 'user' : 'assistant')}"><strong>${escHtml(b.role || '')}</strong><pre>${escHtml(b.text || '')}</pre></div>`;
    }
    if (e.kind === 'tool_call') {
      let a = '';
      try { a = JSON.stringify(b.args || {}); } catch { a = ''; }
      return `<div class="code-cli-ev code-cli-ev--tool"><strong>${escHtml(t('tab.chat.code.cli.tool'))} ${escHtml(b.tool || '')}</strong><pre>${escHtml(a.slice(0, 2000))}</pre></div>`;
    }
    if (e.kind === 'tool_result') {
      return `<div class="code-cli-ev code-cli-ev--result${escHtml(b.ok === false ? ' code-cli-ev--bad' : '')}"><strong>${escHtml(t('tab.chat.code.cli.result'))} ${escHtml(b.tool || '')}</strong><pre>${escHtml(b.text || '')}</pre></div>`;
    }
    if (e.kind === 'model') return `<div class="code-cli-ev"><em>${escHtml(b.model || '')}</em></div>`;
    return '';
  }).join('') + '</div>';
}

/**
 * SPEC §580: what the viewer may offer for a mirrored session, from `GET /v1/code/cli/remote/config` and `/machines`.
 * `state`: `off` (feature off or no machine known: no composer at all), `not_enabled`, `offline`, `notlive`,
 * `login` (can watch, cannot send: not an own client allowed to drive), `ready`. Only `ready` shows the composer.
 */
export function remoteView(conf, machines, session) {
  if (!conf || !conf.enabled || !session) return { state: 'off', machine: null };
  const list = Array.isArray(machines) ? machines : [];
  const m = list.find(x => x && x.session === session.id)
    || list.find(x => x && !x.session && session.machine && x.name === session.machine);
  if (!m) return { state: 'off', machine: null };
  if (m.revoked || !m.armed) return { state: 'not_enabled', machine: m };
  if (!m.online) return { state: 'offline', machine: m };
  if (m.session !== session.id) return { state: 'notlive', machine: m };
  if (!(conf.can_drive ?? conf.web_sender)) return { state: 'login', machine: m };
  return { state: 'ready', machine: m };
}

/** ERI Code's four modes, in the order of its picker; the names are the ones the server takes. */
export const MODES = ['classic', 'plan', 'semi_auto', 'full_auto'];
/** Semi-auto and Full-auto are confirmed first, as in ERI Code (the server insists on `auto_confirmed`). */
export const AUTO_MODES = new Set(['semi_auto', 'full_auto']);

/** The word shown in the status chip; an unknown state from the server shows `offline`. */
export const stateKey = st => ['running', 'idle', 'waiting', 'offline'].includes(st) ? st : 'offline';

/** The body of each message kind: closed shapes, nothing else can be built here. */
export const promptBody = (session, text, nonce) => ({ kind: 'prompt', session, text, nonce });
export const interruptBody = (session, nonce) => ({ kind: 'interrupt', session, nonce });
export const modeBody = (session, mode, nonce) => ({ kind: 'mode', session, mode, nonce, ...(AUTO_MODES.has(mode) ? { auto_confirmed: true } : {}) });
export const answerBody = (session, requestId, decision, remember, nonce) => ({ kind: 'answer', session, request_id: requestId, decision, nonce, ...(remember && decision === 'allow' ? { remember: true } : {}) });

/** The status chip next to the title: running, idle, waiting for you, offline. */
export function stateChipHtml(state, t, escHtml) {
  const k = stateKey(state);
  const word = { running: t('tab.chat.code.cli.remote.state_running'), idle: t('tab.chat.code.cli.remote.state_idle'),
    waiting: t('tab.chat.code.cli.remote.state_waiting'), offline: t('tab.chat.code.cli.remote.state_offline') }[k];
  return `<span class="code-cli-state code-cli-state--${escHtml(k)}" data-code-cli-state>${escHtml(word)}</span>`;
}

/** The mode picker of ERI Code (the same four modes), plus Stop. Only for a machine that speaks protocol 2. */
export function controlsHtml(mode, state, t, escHtml) {
  const names = { classic: t('tab.chat.code.mode.classic'), plan: t('tab.chat.code.mode.plan'),
    semi_auto: t('tab.chat.code.mode.semi_auto'), full_auto: t('tab.chat.code.mode.full_auto') };
  const opts = MODES.map(m => `<option value="${escHtml(m)}"${m === mode ? ' selected' : ''}>${escHtml(names[m])}</option>`).join('');
  const running = state === 'running' || state === 'waiting';
  return `<label class="code-muted">${escHtml(t('tab.chat.code.cli.remote.mode'))} <select data-code-cli-mode>` + opts + '</select></label>'
    + `<button type="button" class="btn chat-page-btn" data-code-cli-stop${running ? '' : ' disabled'}>${escHtml(t('tab.chat.code.cli.remote.stop'))}</button>`;
}

/** The approval cards of the machine's open requests; command and folder are the machine's text and go through `escHtml`. */
export function requestsHtml(requests, t, escHtml) {
  const open = (Array.isArray(requests) ? requests : []).filter(r => r && r.status === 'open');
  if (!open.length) return '';
  return open.map(r => `<div class="code-cli-request" data-code-cli-request="${escHtml(r.id)}" role="group">`
    + `<p><strong>${escHtml(t('tab.chat.code.cli.remote.asks'))}</strong> <span class="code-muted" data-code-cli-ttl>${escHtml(t('tab.chat.code.cli.remote.expires', { s: Math.max(0, Number(r.expires_in) || 0) }))}</span></p>`
    + `<pre class="code-mono">${escHtml(String(r.command || '').slice(0, 1000))}</pre>`
    + (r.cwd ? `<p class="code-muted code-mono">${escHtml(r.cwd)}</p>` : '')
    + `<div class="code-cli-remote-row"><button type="button" class="btn chat-page-btn" data-code-cli-answer="allow" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.code.cli.remote.allow'))}</button>`
    + `<button type="button" class="btn chat-page-btn" data-code-cli-answer="allow-remember" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.code.cli.remote.allow_session'))}</button>`
    + `<button type="button" class="btn chat-page-btn" data-code-cli-answer="deny" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.code.cli.remote.deny'))}</button></div></div>`).join('');
}

/**
 * The composer, like an ERI Code chat: state chip, banner, approval cards, composer, Stop, mode picker. A machine that
 * still speaks the read-only protocol (`machine.read_only`) gets the plain composer with the read-only banner.
 * Every server string goes through `escHtml`.
 */
export function remoteHtml(view, t, escHtml, last, live) {
  if (view.state === 'off') return '';
  const name = view.machine && view.machine.name ? view.machine.name : '';
  if (view.state !== 'ready') {
    const why = view.state === 'login' ? t('tab.chat.code.cli.remote.off_login')
      : view.state === 'offline' ? t('tab.chat.code.cli.remote.offline')
      : view.state === 'notlive' ? t('tab.chat.code.cli.remote.notlive')
      : t('tab.chat.code.cli.remote.not_enabled');
    return `<div class="code-cli-remote code-cli-remote--off" data-code-cli-remote><p class="code-muted">${escHtml(why)}</p></div>`;
  }
  const m = view.machine || {};
  const readOnly = m.read_only !== false;
  const l = live || {};
  const state = stateKey(l.state || m.state);
  const mode = MODES.includes(l.mode) ? l.mode : (MODES.includes(m.mode) ? m.mode : 'classic');
  return `<form class="code-cli-remote" data-code-form="cli-remote" data-code-cli-remote>`
    + `<p class="code-cli-remote-banner"><strong>${escHtml(t('tab.chat.code.cli.remote.title'))}</strong> · ${escHtml(t(readOnly ? 'tab.chat.code.cli.remote.banner' : 'tab.chat.code.cli.remote.banner_driven', { machine: name }))} ${readOnly ? '' : stateChipHtml(state, t, escHtml)}</p>`
    + (readOnly ? '' : '<div data-code-cli-requests>' + requestsHtml(l.requests, t, escHtml) + '</div>')
    + `<textarea name="text" rows="2" maxlength="4000" required placeholder="${escHtml(t('tab.chat.code.cli.remote.placeholder'))}"></textarea>`
    + `<div class="code-cli-remote-row"><button type="submit" class="btn chat-page-btn">${escHtml(t('tab.chat.code.cli.remote.send'))}</button>`
    + (readOnly ? '' : controlsHtml(mode, state, t, escHtml))
    + `<button type="button" class="btn chat-page-btn" data-code-cli-revoke>${escHtml(t('tab.chat.code.cli.remote.revoke'))}</button>`
    + `<span class="code-muted" data-code-cli-remote-status>${escHtml(remoteStatus(last, t))}</span></div></form>`;
}

/** One SSE frame (`event`, `data` text) into the thing the page applies; anything unknown or malformed is dropped. */
export function parseFrame(event, data) {
  let d = null;
  try { d = JSON.parse(data); } catch { return null; }
  if (!d || typeof d !== 'object') return null;
  switch (event) {
    case 'mirror': return Number.isInteger(d.seq) && typeof d.kind === 'string' ? { type: 'mirror', event: d } : null;
    case 'state': return { type: 'state', state: stateKey(d.state), mode: MODES.includes(d.mode) ? d.mode : '', machine: typeof d.machine === 'string' ? d.machine : '', canDrive: d.can_drive === true };
    case 'request': return typeof d.id === 'string' && d.id ? { type: 'request', request: d } : null;
    case 'ack': return typeof d.id === 'string' ? { type: 'ack', ack: { id: d.id, kind: d.kind, status: String(d.status || '') } } : null;
    default: return null;
  }
}

/** The state word of the latest message; unknown statuses from the server show nothing. */
export function remoteStatus(last, t) {
  switch (last && last.status) {
    case 'queued': return t('tab.chat.code.cli.remote.status_queued');
    case 'delivered': return t('tab.chat.code.cli.remote.status_delivered');
    case 'accepted': return t('tab.chat.code.cli.remote.status_accepted');
    case 'refused': return t('tab.chat.code.cli.remote.status_refused');
    case 'done': return t('tab.chat.code.cli.remote.status_done');
    case 'expired': return t('tab.chat.code.cli.remote.status_expired');
    default: return '';
  }
}

/** A fresh idempotency key per send (the server drops a second post with the same one). */
export function newNonce(rand = () => Math.random().toString(36).slice(2)) {
  return ('n' + Date.now().toString(36) + rand() + rand()).replace(/[^A-Za-z0-9]/g, '').slice(0, 40).padEnd(8, '0');
}
