// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Claude Code compatibility for a project (SPEC §791): its `.claude/skills/<name>/SKILL.md` become skills of the session
 * (same SKILL.md format), `.claude/commands/*.md` already become `/name` commands (index.ts) and `.claude/agents/*.md` become
 * sub-agents (subagents.ts, `adaptClaudeAgent`). Skills and agents are instructions the model reads, so they load only for a
 * folder the person trusts (trust.ts, the same list as `.eri/agents`). `.mcp.json` is NOT read: it starts programs; it needs the
 * content-pinned trust of hooks first, and has not got it.
 */
import { existsSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { registerModule } from "./registry.ts";
import { trustedRootsFor } from "./trust.ts";

/** The `.claude/skills` folder of `cwd`, only when a trusted folder contains it and it exists. */
export function claudeSkillDirs(agentDir: string, cwd: string): string[] {
  const here = resolve(cwd);
  if (!trustedRootsFor(agentDir, here).length) return [];
  const d = join(here, ".claude", "skills");
  try {
    return existsSync(d) && statSync(d).isDirectory() ? [d] : [];
  } catch {
    return [];
  }
}

registerModule({
  name: "claude-compat",
  phase: "session",
  order: 30,
  install: ({ pi, agentDir }) => {
    (pi as ExtensionAPI).on("resources_discover", (_e, ctx) => {
      const skillPaths = ctx.cwd ? claudeSkillDirs(agentDir, ctx.cwd) : [];
      return skillPaths.length ? { skillPaths } : undefined;
    });
  },
});
