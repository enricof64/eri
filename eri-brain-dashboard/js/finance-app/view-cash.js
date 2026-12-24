// SPDX-License-Identifier: MPL-2.0
/** ERI Finance (new web UI), «Budget e cassa» second tab, «Cassa e anno». Built in the next step; until then the tab says so. */
import { soonHtml } from './states.js';

export async function loadCash() { return { asOf: '' }; }
export function cashHtml(_data, { h }) { return soonHtml(h, 'cash'); }
export function cashAfter() {}
