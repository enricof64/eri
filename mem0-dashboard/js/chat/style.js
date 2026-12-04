// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The chat's «Style» slider (SPEC §842): five stops around the model's default temperature, described by the SERVER.
 * The registry row of a model carries `style_adjustable`, `style_adjustable_thinking` and `style_options`
 * (`[{id, label: {lang: text}, default}]`); the page renders what it is sent and sends back only the stop's id
 * (`style: -2..2`). It holds no temperature, no step and no label table: the server maps the stop to a temperature,
 * clamped to the model's range. Pure: unit-tested in tests/style.test.mjs.
 */
import { pickLabel } from './reasoning.js';

/** Caps of a registry row (or of `auto`) → `{options, adjustable, adjustableThinking, details}`, or null (no slider). */
export function styleCaps(row) {
  if (!row || !Array.isArray(row.style_options)) return null;
  const options = [];
  const details = {};
  for (const d of row.style_options) {
    const id = d && Number.isInteger(d.id) ? d.id : null;
    if (id === null || details[id]) continue;
    options.push(id);
    details[id] = d;
  }
  if (!options.length || !(row.style_adjustable === true || row.style_adjustable_thinking === true)) return null;
  const def = options.find(o => details[o].default === true);
  return { options, details, adjustable: row.style_adjustable === true,
    adjustableThinking: row.style_adjustable_thinking === true, start: def === undefined ? options[0] : def };
}

/** Whether the slider shows: `reasoningOn` = the reasoning option in force is a level (not «off»). */
export function styleVisible(caps, reasoningOn) {
  if (!caps) return false;
  return reasoningOn ? caps.adjustableThinking : caps.adjustable;
}

/** The stop in force: the chat's own (`stop`, a number or null = none), else the model's default stop. */
export function currentStop(caps, stop) {
  if (!caps) return null;
  return Number.isInteger(stop) && caps.options.includes(stop) ? stop : caps.start;
}

/** The stop a conversation starts from: its own, else its project's default; null = none (the server's rule). */
export function stopFor(conv, project) {
  if (conv && Number.isInteger(conv.style)) return conv.style;
  if (project && Number.isInteger(project.default_style)) return project.default_style;
  return null;
}

/** The turn's field: `{style: id}` once the person (or the chat, or the project) chose a stop, and only when it shows. */
export function turnStyle(caps, stop, reasoningOn) {
  if (!styleVisible(caps, reasoningOn) || !Number.isInteger(stop) || !caps.options.includes(stop)) return {};
  return { style: stop };
}

/** The wording of a stop in the page's language (the server's `label`). */
export function styleText(caps, id, language) {
  const d = caps && caps.details && caps.details[id];
  return d ? pickLabel(d.label, id, language) : String(id);
}
