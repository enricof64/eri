// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Generate image» in the web composer (SPEC §712 / §718): the pure part, no DOM, so `node --test`
 * covers it (tests/image-mode.test.mjs). The server decides everything that matters (who may draw,
 * which aliases exist, which are paid, the Yes card for a paid one); this only shapes what the page
 * shows and what it sends.
 *
 * Contract: `GET /v1/app/image-models` -> `{enabled, default, models:[{id,label,paid,default}]}`.
 * A turn in image mode carries `mode: 'image'` and `image_model` (always named, the default included)
 * for ONE message: a paid alias answers with a Yes/No card and the person's «yes» is a normal message.
 */

/** The server's answer reduced to what the page uses; null = not offered (404, error, disabled, no model). */
export function normalizeOffer(raw) {
  if (!raw || typeof raw !== 'object' || raw.enabled !== true) return null;
  const models = (Array.isArray(raw.models) ? raw.models : [])
    .filter(m => m && typeof m.id === 'string' && m.id.trim())
    .map(m => ({ id: m.id.trim(), label: String(m.label || m.id).trim(), paid: m.paid === true, default: m.default === true }));
  if (!models.length) return null;
  const def = models.find(m => m.id === raw.default) || models.find(m => m.default) || models[0];
  return { models, default: def.id };
}

/** The model a turn uses: the picked one when the server lists it, otherwise the default. */
export function chosenModel(offer, picked) {
  if (!offer) return '';
  return offer.models.some(m => m.id === picked) ? picked : offer.default;
}

/**
 * Can the entry be used right now? Not while editing, with a file in the field, in a read-only chat,
 * during a turn, or in ERI Code (no composer chips there).
 */
export function canUse({ offer, files = 0, readOnly = false, busy = false, editing = false, code = false } = {}) {
  return !!offer && !files && !readOnly && !busy && !editing && !code;
}

/** The fields to add to the WebSocket `text` message, or {} when the turn is not an image turn. */
export function turnFields({ offer, on, picked, text, askAnswer = false, kind = 'send', files = 0 } = {}) {
  if (!offer || !on || kind !== 'send' || askAnswer || files || !String(text || '').trim()) return {};
  return { mode: 'image', image_model: chosenModel(offer, picked) };
}

/** Options of the model selector: `[{key,label,paid}]`; a paid one reads «<name> · paid». */
export function optionRows(offer, paidWord) {
  if (!offer) return [];
  return offer.models.map(m => ({ key: m.id, label: m.paid ? `${m.label} · ${paidWord}` : m.label, paid: m.paid }));
}
