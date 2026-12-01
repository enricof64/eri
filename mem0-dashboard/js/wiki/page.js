// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Entry of the standalone wiki page (wiki.html, `/wiki`; SPEC §806.4a) and of the desktop Wiki window
 * (the desktop app loads the same URL, §806.7). Mounts the SAME view as the Wiki section of ERI Note,
 * without the dashboard shell and without js/app.js. `?project=pr_…` shows one project's pages only.
 */
import { applyStatic } from '../i18n.js';
import { mountWiki } from './view.js';
import { projectFromSearch } from './model.js';

applyStatic();
const main = document.getElementById('main');
mountWiki(main, { project: projectFromSearch(location.search) });
