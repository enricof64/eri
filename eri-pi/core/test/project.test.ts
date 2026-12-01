// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import { gitInfo, projectLabel, tildify } from "../src/project.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-pi-project-"));
after(() => rmSync(tmp, { recursive: true, force: true }));

function repo(name: string, head: string): string {
  const root = join(tmp, name);
  mkdirSync(join(root, ".git"), { recursive: true });
  mkdirSync(join(root, "src", "deep"), { recursive: true });
  writeFileSync(join(root, ".git", "HEAD"), head);
  return root;
}

describe("project facts", () => {
  it("finds the repository and branch from a subdirectory", () => {
    const root = repo("shop", "ref: refs/heads/feat/cart\n");
    assert.deepEqual(gitInfo(join(root, "src", "deep")), { root, branch: "feat/cart" });
    assert.equal(projectLabel(join(root, "src")), "shop · feat/cart");
  });

  it("shows a short commit for a detached HEAD", () => {
    const root = repo("detached", "0123456789abcdef0123456789abcdef01234567\n");
    assert.equal(projectLabel(root), "detached · 0123456");
  });

  it("follows the .git file of a worktree", () => {
    const main = repo("main-clone", "ref: refs/heads/main\n");
    const wtGit = join(main, ".git", "worktrees", "wt1");
    mkdirSync(wtGit, { recursive: true });
    writeFileSync(join(wtGit, "HEAD"), "ref: refs/heads/feat/x\n");
    const wt = join(tmp, "wt1");
    mkdirSync(wt);
    writeFileSync(join(wt, ".git"), `gitdir: ${wtGit}\n`);
    assert.equal(projectLabel(wt), "wt1 · feat/x");
  });

  it("uses the directory name outside a repository", () => {
    const plain = join(tmp, "notes");
    mkdirSync(plain);
    // tmpdir() could sit inside a repository on a developer machine: then there is nothing to check
    if (gitInfo(plain) === null) assert.equal(projectLabel(plain), "notes");
  });

  it("writes the home directory as ~", () => {
    assert.equal(tildify("/home/alice/src/eri", "/home/alice"), "~/src/eri");
    assert.equal(tildify("/home/alice", "/home/alice/"), "~");
    assert.equal(tildify("/home/alicex/eri", "/home/alice"), "/home/alicex/eri");
    assert.equal(tildify("/srv/eri", undefined), "/srv/eri");
  });
});
