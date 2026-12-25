// SPDX-License-Identifier: MPL-2.0
/**
 * Mail text shown as a NAME (subject, sender, display name): the characters that let a sender flip or hide what the person
 * reads are removed at render time. U+202A-202E (embedding and override: "evil" read as "live"), U+2066-2069 (isolates),
 * U+061C, U+200E/200F (direction marks), U+200B (zero-width space), U+2060 (word joiner) and U+FEFF. The zero-width
 * (non-)joiners U+200C/200D stay: emoji sequences and Persian/Indic text need them. The stored message is never changed;
 * the stylesheet isolates the direction of each name (`unicode-bidi: isolate`), so a legitimate right-to-left name cannot
 * reorder the text next to it either.
 */
const SPOOF = /[‪-‮⁦-⁩؜​‎‏⁠﻿]/g;

export function cleanText(s) {
  return String(s == null ? '' : s).replace(SPOOF, '');
}
