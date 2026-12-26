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
import { overview } from './view-overview.js';
import { accounts, holdings } from './view-accounts.js';
import { flows } from './view-budget.js';
import { roles } from './view-roles.js';
import { activity } from './view-activity.js';
import { settings } from './view-settings.js';

export const views = {
  overview,
  accounts,
  holdings,
  flows,
  roles,
  activity,
  settings,
  goals: { load: async () => null, render: (_d, { h }) => soonHtml(h, 'goals') },
  analysis: { load: async () => null, render: (_d, { h }) => soonHtml(h, 'analysis') },
};
