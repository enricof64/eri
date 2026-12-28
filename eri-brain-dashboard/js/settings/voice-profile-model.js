// SPDX-License-Identifier: MPL-2.0
/**
 * Pure helpers of Impostazioni → Telefono e app → «Voce e parola di attivazione» (GET /v1/me/wake-word, DELETE
 * /v1/me/voice-profile). The web page shows which wake word is in use and can erase the person's voice data; it never
 * reads or writes the profile itself (the voiceprint and the raw samples are for the person's own devices only).
 */

/** What the wake-word answer says, made safe to draw. */
export function normalizeWake(data) {
  const d = data && typeof data === 'object' ? data : {};
  return {
    name: typeof d.name === 'string' ? d.name.slice(0, 60) : '',
    enrolled: d.enrolled === true,
    custom: d.source === 'custom',
    label: typeof d.label === 'string' ? d.label.slice(0, 80) : '',
  };
}

/** What the erase answered: `deleted` true when something was removed. */
export const wasDeleted = res => !!(res && typeof res === 'object' && res.deleted === true);

/** The one line that says where the wake word stands. */
export function wakeStateKey(w) {
  if (w.enrolled) return 'tab.sistema.voiceprof.state_enrolled';
  return w.custom ? 'tab.sistema.voiceprof.state_custom' : 'tab.sistema.voiceprof.state_default';
}
