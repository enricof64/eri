// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { SECURITY_REVIEW_PROMPT, installSecurityReview } from "../src/security-review.ts";

describe("/security-review", () => {
  it("sends the read-only security brief as the person's own message, and does nothing else", async () => {
    const sent: string[] = [];
    let cmd: any;
    installSecurityReview({ registerCommand: (n: string, c: any) => (cmd = [n, c]), sendUserMessage: (m: string) => sent.push(m) } as never);
    assert.equal(cmd[0], "security-review");
    await cmd[1].handler("", {});
    assert.deepEqual(sent, [SECURITY_REVIEW_PROMPT]);
    assert.match(SECURITY_REVIEW_PROMPT, /Read only/);
    assert.match(SECURITY_REVIEW_PROMPT, /file:line/);
  });
});
