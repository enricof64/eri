/**
 * Wiki tab — the pure part (docs/design/2026-11-16-wiki-navigation.md): the real
 * tree of a SiYuan wiki, the breadcrumb, the deep-link route and the rows the
 * sidebar draws. No DOM, no imports, so the node tests pin it.
 *
 * A document, as `GET /v1/knowledge/tree` gives it:
 * `{id, title, path, hpath, box, updated}`. `path` is SiYuan's storage path,
 * `/<rootId>/<childId>/<id>.sy`: it is the REAL parent chain. `hpath` is made of
 * titles, so two siblings with the same title (or a title holding a «/») would
 * merge or invent a folder: it is used for display and search, never to build
 * the tree.
 */

const SY = /\.sy$/;
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

/** Natural order: «Book 2» before «Book 10», case and accents ignored. */
export const naturalCompare = (a, b) => collator.compare(String(a || ''), String(b || ''));

/** The ids of a SiYuan path, root first: `/a/b/c.sy` → ['a','b','c']. */
export function pathIds(path) {
  return String(path || '').replace(SY, '').split('/').filter(Boolean);
}

/** Last segment of an hpath, the title a document has in the file tree. */
function titleOf(d) {
  const t = String(d.title || '').replace(/\.md$/, '').trim();
  if (t) return t;
  const h = String(d.hpath || '').split('/').filter(Boolean).pop();
  return (h || '').trim();
}

/**
 * The tree. `notebooks`: `[{id, name}]`, `docs`: see above. Returns
 * `{books: [{id, name, children, count}], byId: Map}`; every node is
 * `{id, title, hpath, box, updated, parent, children, depth}`.
 * - a document whose parent is missing (not in the list) hangs from its notebook:
 *   it stays reachable;
 * - a document with children is both a page and a folder;
 * - a book without documents is dropped; the fullest book comes first, like the
 *   old list, because that is the one opened to work;
 * - siblings: those with children first, then natural order of the title.
 */
export function buildTree(docs, notebooks = []) {
  const byId = new Map();
  for (const d of docs || []) {
    if (!d || !d.id || byId.has(d.id)) continue;
    const ids = pathIds(d.path);
    const parent = ids.length > 1 ? ids[ids.length - 2] : null;
    byId.set(d.id, { id: d.id, title: titleOf(d), hpath: String(d.hpath || ''),
      box: d.box || '', updated: d.updated || '', parent, children: [], depth: 0 });
  }
  const bookMap = new Map();
  const bookOf = box => {
    if (!bookMap.has(box)) {
      const nb = (notebooks || []).find(x => x.id === box);
      bookMap.set(box, { id: box, name: nb ? nb.name : '', children: [], count: 0 });
    }
    return bookMap.get(box);
  };
  for (const node of byId.values()) {
    // A parent that is itself, or that closes a loop, would make the walk below
    // endless: such a document hangs from its notebook instead.
    let p = node.parent && node.parent !== node.id ? byId.get(node.parent) : null;
    for (let hops = 0, q = p; q && hops < 200; hops++, q = q.parent ? byId.get(q.parent) : null) {
      if (q.id === node.id) { p = null; break; }
    }
    if (p && p.box === node.box) { p.children.push(node); } else {
      node.parent = null;
      bookOf(node.box).children.push(node);
    }
    bookOf(node.box).count++;
  }
  const order = (a, b) => (b.children.length > 0) - (a.children.length > 0) || naturalCompare(a.title, b.title);
  const setDepth = (node, depth) => {
    node.depth = depth;
    node.children.sort(order);
    for (const c of node.children) setDepth(c, depth + 1);
  };
  const books = [...bookMap.values()];
  for (const b of books) { b.children.sort(order); for (const c of b.children) setDepth(c, 1); }
  books.sort((a, b) => b.count - a.count || naturalCompare(a.name, b.name));
  return { books, byId };
}

/** The old flat list (`/rag/sources`) in the shape `buildTree` takes: no folders. */
export function flatDocs(items, box) {
  return (items || []).map(x => ({ id: x.id, title: x.title, path: `/${x.id}.sy`, hpath: `/${x.title}`, box }));
}

/** The chain of ancestors of a document, root first, ending with the document. */
export function trail(tree, id) {
  const out = [];
  let node = tree.byId.get(id);
  for (let hops = 0; node && hops < 200; hops++) {
    out.unshift(node);
    node = node.parent ? tree.byId.get(node.parent) : null;
  }
  return out;
}

/**
 * The breadcrumb: `[{kind: 'book'|'doc', id, title}]`. Empty when the document
 * is not in the tree (opened from a search hit before the tree knows it): the
 * caller then falls back to the hpath it has.
 */
export function breadcrumb(tree, id) {
  const chain = trail(tree, id);
  if (!chain.length) return [];
  const book = tree.books.find(b => b.id === chain[0].box);
  const crumbs = [];
  if (book) crumbs.push({ kind: 'book', id: book.id, title: book.name });
  for (const n of chain) crumbs.push({ kind: 'doc', id: n.id, title: n.title });
  return crumbs;
}

/** Previous and next document among the same parent, or `{prev: null, next: null}`. */
export function siblings(tree, id) {
  const node = tree.byId.get(id);
  if (!node) return { prev: null, next: null };
  const list = node.parent ? tree.byId.get(node.parent).children
    : (tree.books.find(b => b.id === node.box) || { children: [] }).children;
  const i = list.indexOf(node);
  return { prev: list[i - 1] || null, next: list[i + 1] || null };
}

/** Open folders: the ancestors of `id` added to `expanded` (a Set of ids, mutated). */
export function expandTo(tree, id, expanded) {
  for (const n of trail(tree, id).slice(0, -1)) expanded.add(n.id);
  const node = tree.byId.get(id);
  if (node) expanded.add(`book:${node.box}`);
  return expanded;
}

/**
 * The rows the sidebar draws, in order: a book is a row `book:<id>` (open unless
 * `closedBooks` holds it — open is the default), a document with children is
 * closed unless `expanded` holds it. `{key, kind, id, title, depth, hasKids,
 * open, count}`; `depth` is the ARIA level minus one.
 */
export function visibleRows(tree, expanded = new Set(), closedBooks = new Set()) {
  const rows = [];
  const walk = (node, depth) => {
    const hasKids = node.children.length > 0;
    const open = hasKids && expanded.has(node.id);
    rows.push({ key: node.id, kind: 'doc', id: node.id, title: node.title, depth, hasKids, open, count: 0 });
    if (open) for (const c of node.children) walk(c, depth + 1);
  };
  for (const b of tree.books) {
    const open = !closedBooks.has(`book:${b.id}`);
    rows.push({ key: `book:${b.id}`, kind: 'book', id: b.id, title: b.name, depth: 0, hasKids: true, open, count: b.count });
    if (open) for (const c of b.children) walk(c, 1);
  }
  return rows;
}

// ── deep links ───────────────────────────────────────────────────────────────

const ID = /^[A-Za-z0-9_-]{6,64}$/;

/** `#wiki/<id>` → the id, or null (anything else, a malformed or too long id). */
export function parseRoute(hash) {
  const m = String(hash || '').match(/^#wiki\/([^/?]+)\/?$/);
  if (!m) return null;
  let id;
  try { id = decodeURIComponent(m[1]); } catch { return null; }
  return ID.test(id) ? id : null;
}

/** The hash of a document; the bare `#wiki` is the tab with no note open. */
export function buildRoute(id) {
  return ID.test(String(id || '')) ? `#wiki/${encodeURIComponent(id)}` : '#wiki';
}

/** True for a hash that belongs to this tab (`#wiki`, `#wiki/<id>`). */
export const isWikiHash = hash => /^#wiki(\/|$)/.test(String(hash || ''));
