// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The small «live brain» card on the Home (SPEC 221.10): a still constellation that lights up while ERI answers the owner.
 * Pure: no DOM, no clock. It runs the SAME reducer and scene as the Graph tab (live-brain-model.js); the only thing it adds is
 * where things sit.
 *
 * PRIVACY BY CONSTRUCTION. The card never loads the graph and never calls `/brain/resolve`: a memory id is hashed to one of
 * the dots, so the browser learns nothing the stream does not already say (ids and counters), no name is ever drawn, and the
 * snapshot (1.5 MB) is not fetched for a decoration. The dots are anonymous by design — the Graph tab is where the names are.
 */
import * as M from './live-brain-model.js';

export const SLOTS = 36;
export const BOX = Object.freeze({ w: 220, h: 92 });

/** FNV-1a, 32 bit: stable across sessions and engines (the same memory always lands on the same dot). */
export function hash32(str) {
  let h = 0x811c9dc5;
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
  return h >>> 0;
}

/** Fixed dot positions in the box: two ellipse rings around the hub, deterministic (no random). */
export function layout(n = SLOTS, box = BOX) {
  const out = [];
  const inner = Math.round(n * 0.4);
  for (let i = 0; i < n; i++) {
    const ring = i < inner ? 0 : 1;
    const count = ring === 0 ? inner : n - inner;
    const k = ring === 0 ? i : i - inner;
    const a = (k / count) * Math.PI * 2 + (ring ? 0.35 : 0);
    const rx = box.w * (ring ? 0.44 : 0.24), ry = box.h * (ring ? 0.4 : 0.22);
    const wob = 1 + 0.08 * Math.sin(i * 12.9898);            // a gentle, repeatable irregularity
    out.push({ id: `s${i}`, x: box.w / 2 + Math.cos(a) * rx * wob, y: box.h / 2 + Math.sin(a) * ry * wob, r: ring ? 2.2 : 2.8 });
  }
  return out;
}

/** The dot a memory id lights. */
export const slotOf = (memoryId, n = SLOTS) => `s${hash32(String(memoryId)) % n}`;

/** What `resolvePending` needs: every id of a slot is on screen, nothing is a neighbour or a cluster. */
export const slotIndex = Object.freeze({ has: id => /^s\d+$/.test(id), known: () => false, bestNeighbour: () => null,
  clusterOf: () => null, hasCluster: () => false });

/** The `resolved` map for the queued memory hits: memory id -> its dot. «other» (someone else's) stays unmapped on purpose. */
export function resolveSlots(items, n = SLOTS) {
  const r = new Map();
  for (const it of items || []) if (it.u !== 'other') r.set(it.m, [slotOf(it.m, n)]);
  return r;
}

/**
 * The scene for the card at `now`: lit dots with pixel positions, the hub level, and whether anything is moving (the loop
 * sleeps otherwise). `state` is a live-brain-model state the caller feeds with `M.apply`.
 */
export function frame(state, now, { reduced = false, box = BOX, dots = layout(SLOTS, box) } = {}) {
  const pos = new Map(dots.map(d => [d.id, { x: d.x, y: d.y, r: d.r }]));
  const hub = { x: box.w / 2, y: box.h / 2 };
  const view = { pos: id => pos.get(id) || null, clusterPos: () => null, linked: () => false, hub, dock: { x: box.w / 2, y: box.h - 8 }, size: { w: box.w, h: box.h } };
  const sc = M.scene(state, now, view, { reduced });
  const lit = sc.nodes.map(n => ({ id: n.key, x: n.x, y: n.y, level: n.level, ring: n.ring }));
  const pulse = sc.pulses.length ? Math.max(...sc.pulses.map(p => 1 - p.p)) : 0;
  const busy = sc.tools.length > 0 || sc.agent !== null;
  return { lit, hub, hubLevel: Math.min(1, (busy ? 0.7 : 0) + pulse * 0.6), voice: sc.voice, agent: sc.agent ? sc.agent.level : 0,
    tools: sc.tools.map(x => x.name).filter(Boolean), active: sc.active };
}
