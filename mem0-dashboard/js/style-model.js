// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Response style» (SPEC §831): Standard or Focus (short, action-first). The pure part, no DOM, no fetch.
 * Focus is the built-in skill `adhd-focus`; the choice is that skill's per-person on/off state
 * (GET /v1/skills, PUT /v1/skills/adhd-focus/state), so it follows the person to every client.
 * It is opt-in: nobody is on Focus unless they, or the upgrade that kept their old default, said so.
 */
export const STYLE_SKILL = 'adhd-focus';
export const STYLES = ['standard', 'focus'];

/** The person's current style from the GET /v1/skills body. Unknown / unreadable = standard. */
export function currentStyle(data) {
  const s = data && Array.isArray(data.skills) ? data.skills.find(x => x && x.id === STYLE_SKILL) : null;
  return s && s.enabled === true ? 'focus' : 'standard';
}

/** The PUT body of a choice. Always explicit (true/false), never a reset: a stored «standard» stays standard. */
export function styleBody(style) {
  if (!STYLES.includes(style)) throw new Error(`unknown response style: ${style}`);
  return { enabled: style === 'focus' };
}

/** False when the server has no such skill (an older server): the control is simply not shown. */
export function styleAvailable(data) {
  return !!(data && Array.isArray(data.skills) && data.skills.some(x => x && x.id === STYLE_SKILL));
}
