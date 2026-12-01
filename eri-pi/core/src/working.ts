// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The working principles of ERI Code (SPEC §152.2): think first, the simplest
 * change, surgical edits, verify before done. One text, `prompts/working.md`,
 * shared with the runner (code-runner appends the same file with
 * `--append-system-prompt`); the `eri` CLI appends it here, once per prompt.
 */
import { readFileSync } from "node:fs";

export const WORKING_PROMPT: string = readFileSync(new URL("../prompts/working.md", import.meta.url), "utf8").trim();

/** The trailers a person asked for, as one instruction; "" when there are none (nothing is ever assumed). */
export function commitTrailersPrompt(trailers: readonly string[] | undefined): string {
  const list = (trailers ?? []).map((t) => t.trim()).filter(Boolean);
  if (!list.length) return "";
  return `Commit message trailers (the person's own setting): end every commit message you write with these trailers, one per line after a blank line, exactly as written:\n${list.map((t) => `- ${t}`).join("\n")}`;
}

/** `systemPrompt` plus the person's commit trailers, if any, never twice. */
export function withCommitTrailers(systemPrompt: string, trailers: readonly string[] | undefined): string {
  const add = commitTrailersPrompt(trailers);
  const sp = systemPrompt ?? "";
  if (!add || sp.includes(add)) return sp;
  return sp ? `${sp.replace(/\s+$/, "")}\n\n${add}` : add;
}

/** `systemPrompt` with the principles at the end, never twice. */
export function withWorkingPrompt(systemPrompt: string): string {
  const sp = systemPrompt ?? "";
  if (!WORKING_PROMPT || sp.includes(WORKING_PROMPT)) return sp;
  return sp ? `${sp.replace(/\s+$/, "")}\n\n${WORKING_PROMPT}` : WORKING_PROMPT;
}
