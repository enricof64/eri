// SPDX-License-Identifier: AGPL-3.0-only
/**
 * "Which project am I in": the git repository and branch of a directory, read
 * from the files (no `git` process at startup), and a path shortened with `~`.
 */
import { existsSync, readFileSync, statSync } from "node:fs";
import { basename, dirname, isAbsolute, join, resolve, sep } from "node:path";

export interface GitInfo {
  /** The repository's top-level directory. */
  root: string;
  /** The branch name, or the short commit for a detached HEAD; null when unreadable. */
  branch: string | null;
}

/** The git repository containing `cwd`, with its branch; null outside a repository. */
export function gitInfo(cwd: string): GitInfo | null {
  let dir = resolve(cwd);
  for (;;) {
    const dotGit = join(dir, ".git");
    if (existsSync(dotGit)) return { root: dir, branch: readBranch(dotGit) };
    const up = dirname(dir);
    if (up === dir) return null;
    dir = up;
  }
}

function readBranch(dotGit: string): string | null {
  try {
    let gitDir = dotGit;
    // a worktree or a submodule: `.git` is a file that points to the real git dir
    if (statSync(dotGit).isFile()) {
      const m = /^gitdir:\s*(.+)$/m.exec(readFileSync(dotGit, "utf8"));
      if (!m) return null;
      gitDir = isAbsolute(m[1].trim()) ? m[1].trim() : resolve(dirname(dotGit), m[1].trim());
    }
    const head = readFileSync(join(gitDir, "HEAD"), "utf8").trim();
    const ref = /^ref:\s*refs\/heads\/(.+)$/.exec(head);
    if (ref) return ref[1];
    return /^[0-9a-f]{7,}$/i.test(head) ? head.slice(0, 7) : null;
  } catch {
    return null;
  }
}

/** "repo · branch" for the header, or the directory name outside a repository. */
export function projectLabel(cwd: string): string {
  const git = gitInfo(cwd);
  if (!git) return basename(resolve(cwd)) || resolve(cwd);
  return [basename(git.root), git.branch].filter(Boolean).join(" · ");
}

/** `path` with the home directory written as `~`. */
export function tildify(path: string, home: string | undefined): string {
  if (!home) return path;
  const h = home.endsWith(sep) ? home.slice(0, -1) : home;
  if (path === h) return "~";
  return path.startsWith(h + sep) ? `~${path.slice(h.length)}` : path;
}
