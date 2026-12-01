// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri <command> --help` / `-h`: the usage of each sub-command, printed to stdout with exit 0 (before this, the
 * shell sub-commands answered «Unknown option: --help»). The texts live with their command (registry.ts, SPEC §791).
 */
import type { Lang } from "@enricof64/eri-pi";
import "./commands.ts";
import { commandSpec } from "./registry.ts";

/** The usage of `command`, or null for a command without one (the default run, `version`). */
export function subcommandHelp(command: string, lang: Lang): string | null {
  return commandSpec(command)?.help[lang] ?? null;
}
