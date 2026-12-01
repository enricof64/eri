// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Google's return to the dashboard after «Connect Google» (SPEC §310).
 *
 * Runs once at boot, before any section loads: when the address carries OUR state
 * (`?code=&state=gg1.…` after the consent screen, or `?error=access_denied&state=gg1.…`) it moves
 * to sessionStorage, the address bar is cleaned (the one-time code must not stay in the history, and
 * Google's `scope`/`authuser`/`prompt` go with it) and Impostazioni → I miei collegamenti opens,
 * where the Google card finishes it with the person's own session. No network here.
 * Only `gg1.` states: GitHub's (`gh1.`) and the MCP sources' (`mo1.`) have their own handlers.
 */
import { RETURN_KEY, returnFrom, cleanReturn } from './tabs/google-connect-model.js';

export function takeGoogleReturn() {
  const ret = returnFrom(location.search);
  if (!ret) return false;
  try {
    sessionStorage.setItem(RETURN_KEY, JSON.stringify(ret));
    localStorage.setItem('sb-set-section', 'collegamenti');
    sessionStorage.setItem('sb-set-focus', 'google');
  } catch { /* private window: the person taps «Connect Google» again */ }
  history.replaceState(null, '', cleanReturn(location.href));
  return true;
}
