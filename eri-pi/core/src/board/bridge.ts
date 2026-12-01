// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The seam between the remote channel (SPEC §771, `remote/remote.ts`) and the session board: `installBoard` fills `apply`,
 * the remote channel calls it for a `board` message. Kept apart so the remote files only gain one dispatch line.
 */
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Op } from "./model.ts";

export interface BoardBridge {
  /** Applies the phone's ops (the closed set, text and ids only). Returns an error code, or null when it took them. */
  apply?: (rev: number, ops: Op[], ctx: ExtensionContext) => string | null;
}

export const boardBridge: BoardBridge = {};
