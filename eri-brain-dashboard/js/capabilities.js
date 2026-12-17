// SPDX-License-Identifier: MPL-2.0
/**
 * The install's capabilities (`GET /v1/capabilities`, SPEC §950), loaded once at start-up and read by the shell, the
 * settings pages and the memory form. A failed or missing answer (an older server) leaves everything unknown:
 * `modules()` is null and nothing is hidden by the capability rule. The rule itself is in capabilities-model.js.
 */
import { api } from './api.js';
import { normalize, categoryList } from './capabilities-model.js';

let state = null;

/** Ask the server; never throws. Returns the normalized state or null. */
export async function load() {
  try {
    state = normalize(await api('/v1/capabilities', { space: false }));
  } catch {
    state = null;
  }
  return state;
}

/** `{finance: false, ...}` or null while unknown. */
export const modules = () => (state ? state.modules : null);
export const categories = () => categoryList(state);
export const addons = () => (state ? state.addons : []);
/** Test/diagnostic hook. */
export function _set(next) { state = next ? normalize(next) : null; }
