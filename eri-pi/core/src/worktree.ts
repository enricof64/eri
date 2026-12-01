// SPDX-License-Identifier: AGPL-3.0-only
/**
 * A git worktree for one sub-agent (`task {worktree: true}`): the child works on its own checkout of HEAD on its
 * own branch, so several children can edit the same repository in parallel without stepping on each other (or on
 * the person's uncommitted work), and the parent merges what it likes.
 *
 *  - base: the repository's HEAD (uncommitted changes of the parent are NOT in it, and the child does not see them);
 *  - where: `<home>/.eri/worktrees/<repo>-<id>` (outside the agent directory, which the policy keeps unwritable);
 *  - branch: `eri/<agent>-<id>`, created with the worktree;
 *  - when the child ends: leftover changes are committed on that branch with the person's OWN git identity (never
 *    one invented here: with none configured they stay uncommitted and the result says so) and the person's commit
 *    trailers; a worktree with nothing in it is removed together with its branch, otherwise it is kept and the
 *    result names the branch, the path and what changed.
 * Every git call runs with the repository's own config switched off where it could run programs (checkpoints.ts
 * `safeEnv`: fsmonitor, hooks, clean/smudge filters, textconv).
 */
import { spawnSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { randomBytes } from "node:crypto";
import { safeEnv } from "./checkpoints.ts";

export interface Worktree {
  /** The repository's top level. */
  root: string;
  dir: string;
  branch: string;
  base: string;
}

export interface WorktreeEnd {
  /** Kept = there is something to look at. */
  kept: boolean;
  /** The one-line account for the model and the person. */
  text: string;
}

const clean = (s: string) => s.replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 30) || "agent";

function git(root: string, base: NodeJS.ProcessEnv, args: string[], timeout = 30000) {
  const r = spawnSync("git", args, { cwd: root, env: safeEnv(root, base), encoding: "utf8", timeout, maxBuffer: 64 * 1024 * 1024, stdio: ["ignore", "pipe", "pipe"] });
  return { ok: r.status === 0, out: (r.stdout ?? "").trim(), err: (r.stderr ?? "").trim() };
}

/** Where worktrees live: next to the person's `.eri` directory, never inside the agent directory itself. */
export function worktreesRoot(agentDir: string, env: NodeJS.ProcessEnv = process.env): string {
  const home = env.HOME || env.USERPROFILE || homedir();
  const want = resolve(join(home, ".eri", "worktrees"));
  const agent = resolve(agentDir);
  const inside = want === agent || want.startsWith(agent + "/") || want.startsWith(agent + "\\");
  return inside ? join(tmpdir(), "eri-worktrees") : want;
}

export function createWorktree(cwd: string, agent: string, o: { agentDir: string; env?: NodeJS.ProcessEnv; id?: string }): Worktree | string {
  const env = o.env ?? process.env;
  const top = git(cwd, env, ["rev-parse", "--show-toplevel"], 5000);
  if (!top.ok || !top.out) return "not in a git repository: a worktree needs one";
  const root = top.out;
  const head = git(root, env, ["rev-parse", "--verify", "HEAD"], 5000);
  if (!head.ok) return "the repository has no commit yet: a worktree needs one";
  const id = o.id ?? randomBytes(3).toString("hex");
  const name = `${clean(agent)}-${id}`;
  const parent = worktreesRoot(o.agentDir, env);
  const dir = join(parent, `${clean(basename(root))}-${id}`);
  const branch = `eri/${name}`;
  try {
    mkdirSync(dirname(dir), { recursive: true });
  } catch (e) {
    return `cannot create ${parent}: ${(e as Error).message}`;
  }
  const r = git(root, env, ["worktree", "add", "-b", branch, dir, head.out]);
  if (!r.ok) return `git worktree add failed: ${r.err.split("\n")[0]}`;
  return { root, dir, branch, base: head.out };
}

/** Commits what the child left, removes the worktree when it holds nothing, and says what is left. */
export function finishWorktree(w: Worktree, o: { task: string; trailers?: readonly string[]; env?: NodeJS.ProcessEnv }): WorktreeEnd {
  const env = o.env ?? process.env;
  let note = "";
  const dirty = git(w.dir, env, ["status", "--porcelain"]);
  if (dirty.ok && dirty.out) {
    const first = o.task.replace(/\s+/g, " ").trim().slice(0, 60);
    const msg = [`eri sub-agent: ${first}`, ...(o.trailers?.length ? ["", ...o.trailers] : [])].join("\n");
    const add = git(w.dir, env, ["add", "-A"]);
    const commit = add.ok ? git(w.dir, env, ["commit", "-q", "-m", msg]) : add;
    if (!commit.ok) note = ` Its changes are NOT committed (${commit.err.split("\n")[0] || "git commit failed"}); look at them in the folder.`;
  }
  const head = git(w.dir, env, ["rev-parse", "HEAD"], 5000);
  const still = git(w.dir, env, ["status", "--porcelain"]);
  const moved = head.ok && head.out !== w.base;
  if (!moved && still.ok && !still.out) {
    git(w.root, env, ["worktree", "remove", "--force", w.dir]);
    git(w.root, env, ["branch", "-D", w.branch]);
    return { kept: false, text: "(worktree: the agent changed nothing, removed)" };
  }
  const stat = moved ? git(w.root, env, ["diff", "--shortstat", `${w.base}..${w.branch}`]).out : "";
  return {
    kept: true,
    text: `[worktree kept: branch ${w.branch}, folder ${w.dir}${stat ? `, ${stat}` : ""}. Review with \`git diff ${w.base.slice(0, 8)}..${w.branch}\`, merge with \`git merge ${w.branch}\`; remove with \`git worktree remove ${w.dir}\`.${note}]`,
  };
}
