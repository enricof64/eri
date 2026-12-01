// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `/security-review` (SPEC §798): a read-only security pass over the current changes, like Claude Code's. It sends the person's
 * own request to the session (nothing runs by itself): the model gathers the diff with read-only commands and, when the `task`
 * tool is there, hands the reading to the read-only `reviewer` agent. `/review` (roles.ts) is the general review.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { registerModule } from "./registry.ts";

export const SECURITY_REVIEW_PROMPT = [
  "Do a SECURITY review of the changes in this working tree (`git diff` against the base branch plus untracked files; if there is no diff, the files I name). Read only: change nothing, run only read-only commands.",
  "If the `task` tool is available, delegate the reading to the read-only `reviewer` agent with a complete brief (which files, what to look for) and judge its answer yourself.",
  "Look for: injection (SQL, shell, template, path traversal), authentication and authorisation gaps, secrets or tokens in code or logs, unsafe deserialisation, SSRF and open redirects, missing input validation at trust boundaries, weak crypto, race conditions on files or money, dependencies added without a pin.",
  "Report each finding as `file:line`, the attack in one sentence, the fix in one sentence, and a confidence (high/medium/low). Separate what you verified in the code from what you suspect. If you find nothing, say what you checked.",
].join("\n");

export function installSecurityReview(pi: ExtensionAPI): void {
  pi.registerCommand("security-review", {
    description: "Security review of the current changes (read-only)",
    handler: async () => {
      pi.sendUserMessage(SECURITY_REVIEW_PROMPT);
    },
  });
}

registerModule({ name: "security-review", phase: "session", order: 40, install: ({ pi }) => installSecurityReview(pi) });
