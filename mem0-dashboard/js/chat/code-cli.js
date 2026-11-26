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
 * `login` (can watch, cannot send: not the web login), `ready`. Only `ready` shows the composer.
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
  if (!conf.web_sender) return { state: 'login', machine: m };
  return { state: 'ready', machine: m };
}

/** The composer: visibly not a normal chat. Every server string goes through `escHtml`. */
export function remoteHtml(view, t, escHtml, last) {
  if (view.state === 'off') return '';
  const name = view.machine && view.machine.name ? view.machine.name : '';
  if (view.state !== 'ready') {
    const why = view.state === 'login' ? t('tab.chat.code.cli.remote.off_login')
      : view.state === 'offline' ? t('tab.chat.code.cli.remote.offline')
      : view.state === 'notlive' ? t('tab.chat.code.cli.remote.notlive')
      : t('tab.chat.code.cli.remote.not_enabled');
    return `<div class="code-cli-remote code-cli-remote--off" data-code-cli-remote><p class="code-muted">${escHtml(why)}</p></div>`;
  }
  return `<form class="code-cli-remote" data-code-form="cli-remote" data-code-cli-remote>`
    + `<p class="code-cli-remote-banner"><strong>${escHtml(t('tab.chat.code.cli.remote.title'))}</strong> · ${escHtml(t('tab.chat.code.cli.remote.banner', { machine: name }))}</p>`
    + `<textarea name="text" rows="2" maxlength="4000" required placeholder="${escHtml(t('tab.chat.code.cli.remote.placeholder'))}"></textarea>`
    + `<div class="code-cli-remote-row"><button type="submit" class="btn chat-page-btn">${escHtml(t('tab.chat.code.cli.remote.send'))}</button>`
    + `<button type="button" class="btn chat-page-btn" data-code-cli-revoke>${escHtml(t('tab.chat.code.cli.remote.revoke'))}</button>`
    + `<span class="code-muted" data-code-cli-remote-status>${escHtml(remoteStatus(last, t))}</span></div></form>`;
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
