// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Pure composer logic the web chat shares with the Android app's composer
 * (`apps/brain-android/app-chat/.../ui/Composer.kt`, `voice/ComposerVoice.kt`,
 * `core/assist/.../voice/Dictation.kt`). No DOM here, so `node --test` covers
 * it directly: tests/composer.test.mjs.
 */

/**
 * Something to send: non-blank text, or at least one attached file. Mirrors
 * Android's `ComposerVoice.primary` (text.isNotBlank() || hasAttachments) —
 * the condition under which the composer's send control shows the "ready"
 * arrow instead of the idle ERI orb.
 */
export function hasDraft(text, hasFiles) {
  return !!(String(text || '').trim() || hasFiles);
}

/**
 * A dictated transcript merged into whatever is already typed — ported
 * verbatim from the Android app's `DictationSession.insert`
 * (core/assist/src/commonMain/.../voice/Dictation.kt:399): it only ever
 * appends to the draft, joining on whitespace when the draft doesn't already
 * end in one, so dictation never overwrites text the person typed by hand.
 */
export function insertDictation(current, text) {
  const t = String(text || '').trim();
  if (!t) return current || '';
  const c = String(current || '');
  if (!c.trim()) return t;
  return /[ \n]$/.test(c) ? c + t : `${c} ${t}`;
}
