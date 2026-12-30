// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Files page, "Projects" space: folder links and favourites (SPEC 1012). Pure part: no DOM, no fetch, so `node --test` covers it.
 * Routes (the Files server's, behind `/files-api/`, all 404 while ERI_FILES_FOLDER_LINKS is off):
 *   GET|POST /v1/files/{space}/items/{uid}/links, DELETE .../links/{id}, GET|PUT /v1/files/favourites, DELETE /v1/files/favourites/{id}.
 * A link is a pointer, not a copy and not a tree entry: the page merges it into the folder's listing. The server decides who may
 * open it and answers the same `unavailable` for every reason, so this file never guesses why.
 */
import { BASE } from './model.js';

export const FAVOURITES_URL = `${BASE}/favourites`;
export const MAX_LABEL = 80;
export const MAX_LINKS = 50;

const str = v => (typeof v === 'string' ? v : '');
const list = v => (Array.isArray(v) ? v : []);

export const linksUrl = (space, folder) => `${BASE}/${encodeURIComponent(space)}/items/${encodeURIComponent(folder)}/links`;
export const linkUrl = (space, folder, id) => `${linksUrl(space, folder)}/${encodeURIComponent(String(id))}`;
export const favouriteUrl = id => `${FAVOURITES_URL}/${encodeURIComponent(String(id))}`;

/** A space of the Projects kind (the server sets `kind = projects`; nothing else grows links). */
export const isProjects = space => str(space?.kind) === 'projects';

/** The chooser order: Projects spaces first, then the rest in the order the server gave. */
export function orderSpaces(spaces) {
  const all = list(spaces);
  return [...all.filter(isProjects), ...all.filter(s => !isProjects(s))];
}

/**
 * The spaces a link may point into: any space the person reaches from its root, except Projects spaces (a link points at what
 * lives elsewhere). A folder-only grant has no root, so it is not offered here (it stays reachable from "Shared").
 */
export const linkableSpaces = spaces => list(spaces).filter(s => !isProjects(s) && s?.root !== null && s?.role !== 'folder' && str(s?.name));

/** A target in a space that is shared with the person, not theirs, is linked only after they confirm. */
export const needsConfirm = space => space?.manage === false;

function readTarget(x) {
  if (!x || typeof x !== 'object') return null;
  const space = str(x.space), id = str(x.id);
  return space && id ? { space, id, name: str(x.name), parent: str(x.parent_name) } : null;
}

/** `GET .../links`, defensively. `unavailable` always has no target, whatever the server said. */
export function readLinks(body) {
  const links = list(body?.links).map(x => {
    const target = x?.state === 'ok' ? readTarget(x.target) : null;
    return { id: x?.id, label: str(x?.label) || target?.name || '', state: target ? 'ok' : 'unavailable', target, by: str(x?.created_by) };
  }).filter(x => x.id !== undefined && x.id !== null);
  return { writable: body?.writable === true, links };
}

/** `GET /favourites`, defensively. */
export function readFavourites(body) {
  return list(body?.favourites).map(x => {
    const target = x?.state === 'ok' ? readTarget(x.target) : null;
    return { id: x?.id, label: str(x?.label) || target?.name || '', state: target ? 'ok' : 'unavailable', target };
  }).filter(x => x.id !== undefined && x.id !== null);
}

/** The favourite that points at this folder, if any. */
export const favouriteFor = (favs, space, id) => list(favs).find(f => f.target && f.target.space === space && f.target.id === id) || null;

/** The label a person typed: trimmed, 1 to 80 characters, no control characters; `null` means "use the folder's own name". */
export function cleanLabel(raw) {
  const s = String(raw ?? '').replace(/[\u0000-\u001f\u007f]/g, ' ').trim();
  return s && s.length <= MAX_LABEL ? s : null;
}

/** The body that adds a link. `allowShared` only after the person confirmed. */
export function addBody(target, label, allowShared) {
  const b = { target_space: target.space, target: target.id };
  const l = cleanLabel(label);
  if (l) b.label = l;
  if (allowShared) b.allow_shared = true;
  return b;
}

/** The body that adds a favourite. */
export function favouriteBody(space, id, label) {
  const b = { space, id };
  const l = cleanLabel(label);
  if (l) b.label = l;
  return b;
}

/** Where a link points, for people: "Taxes / Nova" (the folder and the one above it), or just the name. */
export const placeOf = target => (target ? [target.parent, target.name].filter(Boolean).join(' / ') : '');

/**
 * The plain-words key for a failed link or favourite call (the server's codes of SPEC 1012.4).
 * `shared_target` is not an error to show: the page asks the person to confirm, then sends again with `allow_shared`.
 */
export function errorKey(status, code) {
  if (!status) return 'tab.files.ln_err_network';
  switch (code) {
    case 'would_loop': return 'tab.files.ln_err_loop';
    case 'already_inside': return 'tab.files.ln_err_inside';
    case 'exists': return 'tab.files.ln_err_exists';
    case 'too_many_links': return 'tab.files.ln_err_cap';
    case 'not_a_folder': return 'tab.files.ln_err_not_folder';
    case 'bad_label': return 'tab.files.ln_err_label';
    default: break;
  }
  if (status === 401) return 'tab.files.denied';
  if (status === 403) return 'tab.files.ln_err_forbidden';
  if (status === 404) return 'tab.files.ln_err_not_found';
  if (status === 408 || status === 502 || status === 503 || status === 504) return 'tab.files.ln_err_network';
  return 'tab.files.ln_err_unknown';
}

/** True when a failed add only needs the person's confirmation to go through. */
export const isSharedTarget = (status, code) => status === 403 && code === 'shared_target';

/** The shared project folders of a folder-only grant in one space: where the person starts (they cannot list the space root). */
export function sharedFolders(shared, spaceName) {
  return list(shared?.withMe).filter(x => x.space === spaceName && x.kind === 'folder' && x.item);
}

/** Whether the person has no way into the space root (only some folders of it were shared). */
export const folderOnly = space => space?.role === 'folder' || (space?.root === null && list(space?.shared_roots).length > 0);

/** Whether a folder of a Projects space shows the links strip: any folder below the space root. */
export const showsLinks = (space, folderId) => isProjects(space) && str(folderId) !== '';
