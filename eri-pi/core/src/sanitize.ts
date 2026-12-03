// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Terminal-escape hygiene for text that comes from outside the person's own hands: a web page, a model's tool
 * arguments, a hook's output. A raw ESC in such text can recolour or rewrite the screen (hide the command an
 * approval prompt is asking about), set the window title, or (OSC 52) write the clipboard.
 *
 *  - `stripTerminalEscapes`: removes the sequences (CSI, OSC, DCS/SOS/PM/APC, two-byte ESC forms), the other control
 *    characters (C0 except tab and newline, DEL, C1) and the bidirectional/invisible formatting characters. For text
 *    that is only read (web content shown in the transcript).
 *  - `showControls`: keeps the text but makes every such character VISIBLE (`\x1b`, `‮`): for a prompt where the
 *    person must see exactly what would run, nothing hidden and nothing silently dropped.
 */

// ESC [ … final | ESC ] … (BEL | ESC \) | ESC P/X/^/_ … ESC \ | ESC + one intermediate/final byte; the 8-bit C1 forms too
/* eslint-disable no-control-regex */
const SEQUENCES = new RegExp(
  [
    "(?:\\x1b\\[|\\x9b)[0-?]*[ -/]*[@-~]?", // CSI (7-bit and 8-bit)
    "(?:\\x1b\\]|\\x9d)[^\\x07\\x1b\\x9c]*(?:\\x07|\\x1b\\\\|\\x9c)?", // OSC (BEL, ST or unterminated up to the end of the run)
    "(?:\\x1b[PX^_]|[\\x90\\x98\\x9e\\x9f])[^\\x1b\\x9c]*(?:\\x1b\\\\|\\x9c)?", // DCS, SOS, PM, APC
    "\\x1b[ -/]*[0-~]?", // anything else after ESC
  ].join("|"),
  "g",
);
const CONTROLS = /[\x00-\x08\x0b-\x1f\x7f-\x9f]/g;
/** Bidi overrides/isolates, zero-width and word-joiner characters, BOM, interlinear annotation, Unicode tag characters. */
const INVISIBLE = /[​-‏‪-‮⁠-⁤⁦-⁩﻿￹-￻]|[\u{e0000}-\u{e007f}]/gu;
/* eslint-enable no-control-regex */

export function stripTerminalEscapes(s: string): string {
  return s.replace(SEQUENCES, "").replace(CONTROLS, "").replace(INVISIBLE, "");
}

const hex = (c: string): string => {
  const n = c.codePointAt(0) ?? 0;
  return n <= 0xff ? `\\x${n.toString(16).padStart(2, "0")}` : `\\u${n.toString(16).padStart(4, "0")}`;
};

/** Control, escape and invisible characters shown as `\xNN` / `\uNNNN`; tab and newline stay. */
export function showControls(s: string): string {
  return s.replace(CONTROLS, hex).replace(INVISIBLE, (c) => (c.length > 1 ? `\\u{${(c.codePointAt(0) ?? 0).toString(16)}}` : hex(c)));
}
