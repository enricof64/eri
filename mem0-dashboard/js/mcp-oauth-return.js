// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The provider's return to the dashboard after «Connect» on an OAuth tool source (SPEC §247).
 *
 * Runs once at boot, before any section loads: when the address carries our `state` (`mo1.…`) with
 * the provider's `code` (or an `error`), the answer moves to sessionStorage, the address bar is
 * cleaned (the one-time code must not stay in the history) and Studio → Tool sources opens, which
 * finishes the exchange with the person's own session. No network here. Pattern of github-return.js.
 */
import { RETURN_KEY, returnFrom, cleanReturn } from './chat/mcp-oauth-model.js';

export function takeMcpOauthReturn() {
  const ret = returnFrom(location.search);
  if (!ret) return false;
  try {
    sessionStorage.setItem(RETURN_KEY, JSON.stringify(ret));
    sessionStorage.setItem('sb-studio-link', JSON.stringify({ sub: 'sources' }));
  } catch { /* private window: the person presses Connect again */ }
  history.replaceState(null, '', cleanReturn(location.href));
  return true;
}
