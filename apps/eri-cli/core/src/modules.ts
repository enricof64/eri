// SPDX-License-Identifier: MPL-2.0
/**
 * Every module of the extension, imported for its side effect (each calls `registerModule`, registry.ts, SPEC §791).
 * A new module = a new file + one line here; the order of the lines does not matter (`order` in the registration does).
 */
import "./advisor-hints.ts";
import "./checkpoints.ts";
import "./claude-compat.ts";
import "./docs/module.ts";
import "./hooks.ts";
import "./loopguard.ts";
import "./security-review.ts";
import "./toolfix.ts";
import "./untrusted.ts";
import "./web.ts";
import "./scheduler.ts";
import "./project-rules.ts";
