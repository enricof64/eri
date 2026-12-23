// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the screens. Each one is `{ load(ctx), render(data, ctx), after?(el, data, ctx) }`:
 * `load` fetches (it may reject with a contract error), `render` is pure markup, `after` wires what needs the DOM.
 * `ctx` = `{ client, h, prefs, route, signal, caps }`; `h` = `{ t, href, f }`.
 *
 * What exists today is wired to the routes that exist today; every part the server does not provide yet says so
 * (`soonHtml`) instead of showing a zero or an empty chart.
 */
import { soonHtml } from './states.js';

export const views = {
  // replaced by the real screens in the next steps of the rollout; until then the classic views carry the content
  overview: { load: async () => null, render: (_d, { h }) => soonHtml(h, 'next') },
  accounts: { load: async () => null, render: (_d, { h }) => soonHtml(h, 'next') },
  holdings: { load: async () => null, render: (_d, { h }) => soonHtml(h, 'next') },
  flows: { load: async () => null, render: (_d, { h }) => soonHtml(h, 'flows') },
  goals: { load: async () => null, render: (_d, { h }) => soonHtml(h, 'goals') },
  analysis: { load: async () => null, render: (_d, { h }) => soonHtml(h, 'analysis') },
};
