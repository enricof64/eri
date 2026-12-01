// SPDX-License-Identifier: AGPL-3.0-only
/**
 * GitHub's return to the dashboard after «Connetti GitHub» (SPEC §89).
 *
 * Runs once at boot, before any section loads: when the address carries
 * GitHub's parameters (`?code=&state=gh1.…` after the sign-in, or
 * `?installation_id=&setup_action=` after choosing repositories) they move to
 * sessionStorage, the address bar is cleaned (the one-time code must not stay
 * in the history) and Impostazioni → I miei collegamenti opens, where the
 * GitHub card finishes it. No network here.
 */
import { RETURN_KEY, returnFrom, cleanReturn } from './tabs/github-connect-model.js';

export function takeGithubReturn() {
  const ret = returnFrom(location.search);
  if (!ret) return false;
  try {
    sessionStorage.setItem(RETURN_KEY, JSON.stringify(ret));
    localStorage.setItem('sb-set-section', 'collegamenti');
  } catch { /* private window: the person taps «Connetti GitHub» again */ }
  history.replaceState(null, '', cleanReturn(location.href));
  return true;
}
