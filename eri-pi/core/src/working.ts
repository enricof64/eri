/**
 * The working principles of ERI Code (SPEC §152.2): think first, the simplest
 * change, surgical edits, verify before done. One text, `prompts/working.md`,
 * shared with the runner (code-runner appends the same file with
 * `--append-system-prompt`); the `eri` CLI appends it here, once per prompt.
 */
import { readFileSync } from "node:fs";

export const WORKING_PROMPT: string = readFileSync(new URL("../prompts/working.md", import.meta.url), "utf8").trim();

/** `systemPrompt` with the principles at the end, never twice. */
export function withWorkingPrompt(systemPrompt: string): string {
  const sp = systemPrompt ?? "";
  if (!WORKING_PROMPT || sp.includes(WORKING_PROMPT)) return sp;
  return sp ? `${sp.replace(/\s+$/, "")}\n\n${WORKING_PROMPT}` : WORKING_PROMPT;
}
