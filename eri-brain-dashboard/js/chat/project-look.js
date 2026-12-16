// SPDX-License-Identifier: MPL-2.0
// A project's icons and the pick rule (SPEC §21.8).
export const PROJECT_ICONS = ['📁', '💼', '🏠', '✈️', '💡', '📚', '🛠️', '🎯', '🧪', '💰', '❤️', '🎨'];

/** The icon after a tap: the tapped one, or none when it was already the picked one. */
export function pickIcon(current, tapped) { return current === tapped ? '' : tapped; }

/** What an edit sends for the icon: "" clears it (the server reads "" as none), null = a new folder with none. */
export function iconForSave(value, editing) { return value || (editing ? '' : null); }
