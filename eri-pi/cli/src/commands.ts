// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Every command (and global-flag) module, imported for its side effect: each one calls `registerCommand` / `registerGlobalFlag` (registry.ts, SPEC §791).
 * A new command = a new file + one line here; the order of the lines does not matter (`order` in the spec does).
 */
import "./about.ts";
import "./acp.ts";
import "./brain-cmd.ts";
import "./budget-cmd.ts";
import "./completion.ts";
import "./docs-cmd.ts";
import "./key-cmd.ts";
import "./login.ts";
import "./model-cmd.ts";
import "./output-format.ts";
import "./profile-cmd.ts";
import "./remote-cmd.ts";
import "./shell-cmd.ts";
import "./sync-cmd.ts";
import "./update.ts";
