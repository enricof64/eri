// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «ERI» on mobile: the conversation of the dock, full screen (handoff PWA).
 * The raised orb of the bottom bar opens it; on desktop the dock does the
 * same job in the third column.
 */
import { mountPage } from '../dock.js';

export async function init(el) {
  mountPage(el);
}

export function refresh() { /* the conversation lives in dock.js */ }
