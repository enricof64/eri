// SPDX-License-Identifier: MPL-2.0
/**
 * The shared network-guard cases (shared/netguard-golden/cases.jsonl, SPEC R2), `eripi` profile: `isPrivateAddress`
 * (addresses) and `checkUrl` of web.ts (URL, WHATWG parsing, DNS answer). The same file runs against the Python copies and the
 * Rust crate `eri-netguard`; only verdicts are compared. See shared/netguard-golden/README.md.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { isPrivateAddress } from "../src/netguard.ts";
import { checkUrl } from "../src/web.ts";
import { repoRoot } from "./util.ts";

interface Case {
  id: number;
  group: string;
  kind: string;
  input: string;
  dns?: Record<string, string[]>;
  expect: Record<string, string>;
}

const cases = readFileSync(join(repoRoot(), "shared/netguard-golden/cases.jsonl"), "utf8")
  .trim()
  .split("\n")
  .map((l) => JSON.parse(l) as Case)
  .filter((c) => c.expect.eripi !== "n/a");

describe("netguard golden cases (eripi profile)", () => {
  it("the file is there and has addresses and URLs", () => {
    assert.ok(cases.length > 200);
    assert.ok(cases.some((c) => c.kind === "ip") && cases.some((c) => c.kind === "url"));
  });
  for (const c of cases) {
    it(`${c.id} ${c.group}: ${JSON.stringify(c.input)} -> ${c.expect.eripi}`, async () => {
      let got: string;
      if (c.kind === "ip") got = isPrivateAddress(c.input) ? "block" : "allow";
      else {
        const dns = c.dns ?? {};
        const resolve = async (host: string): Promise<string[]> => {
          if (host in dns) return dns[host];
          throw new Error("no such host");
        };
        got = (await checkUrl(c.input, resolve)) === null ? "allow" : "block";
      }
      assert.equal(got, c.expect.eripi);
    });
  }
});
