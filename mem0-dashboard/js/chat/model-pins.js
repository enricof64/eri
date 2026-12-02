// SPDX-License-Identifier: AGPL-3.0-only
/**
 * SPEC §73.3: the cloud models a person pinned to the top of the model picker (pure, no DOM). The same rules as the apps'
 * `ModelPins` (Kotlin); the list lives on the server (`pinned_models` of the chat preferences) and follows the person.
 * `pins` null/undefined (never customised) and `[]` both mean «nothing pinned»: no provider is favoured by default, the model
 * in use stays up (the picker adds it) and the other cloud models are under «More models», open while nothing is pinned.
 */

/** The pinned ids that still exist among `cloudIds` (the server's cloud models, in order), in the person's order. */
export function effectivePins(cloudIds, pins) {
  const ids = Array.isArray(cloudIds) ? cloudIds : [];
  if (!Array.isArray(pins)) return [];
  const known = new Set(ids);
  return pins.filter((id, i) => known.has(id) && pins.indexOf(id) === i);
}

/** `id` pinned (at the end) or unpinned. */
export function togglePin(cloudIds, pins, id) {
  const now = effectivePins(cloudIds, pins);
  return now.includes(id) ? now.filter(x => x !== id) : [...now, id];
}

/** `id` one place up (delta -1) or down (+1) among the pinned; unchanged at the ends or when not pinned. */
export function movePin(cloudIds, pins, id, delta) {
  const now = effectivePins(cloudIds, pins);
  const from = now.indexOf(id);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= now.length) return now;
  now.splice(to, 0, now.splice(from, 1)[0]);
  return now;
}
