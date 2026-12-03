// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The vector tiles of a `map` artifact (SPEC §102), brought INTO the sandboxed frame by this page.
 *
 * The viewer frame has an opaque origin and no network of its own that could carry the chat's session
 * cookie, so it asks its parent: `{eri: 'map/1', type: 'tile', id, z, x, y}`; this page fetches
 * `<base>/v1/map/tiles/{z}/{x}/{y}.mvt` (same origin, with the cookie) and answers with the bytes
 * `{eri, type: 'tile', id, status, data: ArrayBuffer}`. Nothing else is ever sent to a frame, and the frame
 * can only ask for a tile: three integers, never a URL.
 *
 * A message is served only if ALL hold: it comes from THE frame of the artifact shown now (`event.source`)
 * and that artifact is a `map` (never an `html` artifact, which runs the model's script); its origin is
 * `'null'` (the sandbox has no `allow-same-origin`); its shape is exactly the schema below; at most
 * MAX_INFLIGHT requests are open at once. Pure helpers (node tests) plus the listener.
 */

export const MAP_PROTOCOL = 'map/1';
export const MAX_ZOOM = 15;
export const MAX_INFLIGHT = 8;
export const MAX_TILE_BYTES = 2 * 1024 * 1024;

/** A validated tile request, or null. */
export function parseTileRequest(data) {
  if (!data || typeof data !== 'object' || Array.isArray(data) || data.eri !== MAP_PROTOCOL || data.type !== 'tile') return null;
  const keys = Object.keys(data);
  if (keys.length !== 6 || keys.some(k => !['eri', 'type', 'id', 'z', 'x', 'y'].includes(k))) return null;
  const { id, z, x, y } = data;
  if (![id, z, x, y].every(Number.isInteger) || id < 1 || id > 1e9) return null;
  if (z < 0 || z > MAX_ZOOM) return null;
  const n = 2 ** z;
  if (x < 0 || x >= n || y < 0 || y >= n) return null;
  return { id, z, x, y };
}

/** `fetchTile(z, x, y)` over the chat's own proxy path: `{status, data?}`; never throws. */
export function tileFetcher(base, fetchFn = (...a) => fetch(...a)) {
  return async (z, x, y) => {
    try {
      const r = await fetchFn(`${base}/v1/map/tiles/${z}/${x}/${y}.mvt`, { credentials: 'same-origin' });
      if (r.status === 204) return { status: 204 };
      if (!r.ok) return { status: r.status };
      const data = await r.arrayBuffer();
      return data.byteLength > MAX_TILE_BYTES ? { status: 413 } : { status: 200, data };
    } catch { return { status: 502 }; }
  };
}

/**
 * Listen for tile requests. `current(source)` returns `{frame, type}` of the frame shown now or null.
 * Returns the function that stops listening.
 */
export function listenMapTiles({ win = window, current, fetchTile, maxInflight = MAX_INFLIGHT }) {
  const open = new WeakMap();                       // frame window -> requests in flight
  const handler = async e => {
    const c = current(e.source);
    if (!c || c.type !== 'map' || !c.frame || e.source !== c.frame.contentWindow) return;
    if (e.origin !== 'null') return;
    const q = parseTileRequest(e.data);
    if (!q) return;
    const n = open.get(e.source) || 0;
    if (n >= maxInflight) return;
    open.set(e.source, n + 1);
    let res;
    try { res = await fetchTile(q.z, q.x, q.y); } catch { res = { status: 502 }; }
    open.set(e.source, Math.max(0, (open.get(e.source) || 1) - 1));
    const now = current(e.source);                  // the panel may have moved on while the tile loaded
    if (!now || now.frame !== c.frame) return;
    const msg = { eri: MAP_PROTOCOL, type: 'tile', id: q.id, status: res.status, data: res.data };
    // targetOrigin '*': the frame's origin is opaque; what goes out is a public map tile
    if (res.data) e.source.postMessage(msg, '*', [res.data]);
    else e.source.postMessage({ ...msg, data: undefined }, '*');
  };
  win.addEventListener('message', handler);
  return () => win.removeEventListener('message', handler);
}
