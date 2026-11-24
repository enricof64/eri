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
