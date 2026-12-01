// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `/checkpoints` and `/undo`: before every user turn in a git repository the
 * working tree is snapshotted, so a turn that went wrong can be taken back.
 * Idea from Pi's examples/extensions/git-checkpoint.ts (MIT), rebuilt on git
 * plumbing so that nothing the person sees changes:
 *  - the snapshot is a commit made from a TEMPORARY index (`GIT_INDEX_FILE`):
 *    the real index, the branch, HEAD and the stash list are never touched;
 *  - it lives under `refs/eri/checkpoints/<session>/<n>` (never pushed by default);
 *  - what .gitignore ignores is not in it, nor untracked files over 5 MB.
 *
 * Git can run programs named in a repository's own config (`core.fsmonitor`,
 * `filter.<n>.clean`, diff textconv). Every git call here switches those off
 * in command scope (GIT_CONFIG_COUNT, the way code-runner's gitsafe.py does),
 * runs no hooks (plumbing only) and no `git -c` from the model.
 *
 * `/undo [n]` restores the tree to how it was BEFORE the n-th last turn, after
 * showing `git diff --stat` and asking. It touches only the files that differ
 * between that snapshot and now (a file created since is deleted, the others
 * are written back), always inside the repository, never through `git reset`
 * or `checkout`. A snapshot of «now» is taken first, so an undo can be undone.
 */
import { registerModule } from "./registry.ts";
import { spawnSync } from "node:child_process";
import { chmodSync, lstatSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve, sep } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";

export const BIG_FILE = 5 * 1024 * 1024;
export const MAX_PER_SESSION = 50;
export const KEEP_DAYS = 14;
const REF_ROOT = "refs/eri/checkpoints";

export interface Checkpoint {
  ref: string;
  n: number;
  commit: string;
  tree: string;
  time: number;
  label: string;
}

/** Command-scope overrides that stop a repository's own config from running programs. */
export function safeEnv(cwd: string, base: NodeJS.ProcessEnv, extra: Record<string, string> = {}): NodeJS.ProcessEnv {
  const pairs: [string, string][] = [
    ["core.fsmonitor", "false"],
    ["core.hooksPath", "/dev/null"],
    ["core.untrackedCache", "false"],
    ["commit.gpgSign", "false"],
    ["core.autocrlf", "false"],
  ];
  const list = spawnSync("git", ["config", "--list", "-z"], { cwd, env: { ...base, GIT_OPTIONAL_LOCKS: "0" }, encoding: "utf8", timeout: 3000 });
  if (list.status === 0) {
    const seen = new Set<string>();
    for (const entry of list.stdout.split("\0")) {
      const key = entry.split("\n")[0];
      const m = /^(filter\..+\.(?:clean|smudge|process)|diff\..+\.(?:textconv|command)|diff\.external)$/i.exec(key);
      if (m && !seen.has(key.toLowerCase())) {
        seen.add(key.toLowerCase());
        pairs.push([key, ""]);
      }
    }
  }
  const env: NodeJS.ProcessEnv = { ...base, GIT_OPTIONAL_LOCKS: "0", GIT_TERMINAL_PROMPT: "0", GIT_CONFIG_COUNT: String(pairs.length), ...extra };
  pairs.forEach(([k, v], i) => {
    env[`GIT_CONFIG_KEY_${i}`] = k;
    env[`GIT_CONFIG_VALUE_${i}`] = v;
  });
  return env;
}

export class Checkpoints {
  readonly root: string;
  private env: NodeJS.ProcessEnv;

  private constructor(root: string, base: NodeJS.ProcessEnv) {
    this.root = root;
    this.env = safeEnv(root, base);
  }

  /** The repository containing `cwd`, or null. */
  static open(cwd: string, base: NodeJS.ProcessEnv = process.env): Checkpoints | null {
    const r = spawnSync("git", ["rev-parse", "--show-toplevel"], { cwd, env: { ...base, GIT_OPTIONAL_LOCKS: "0" }, encoding: "utf8", timeout: 3000 });
    if (r.status !== 0 || !r.stdout.trim()) return null;
    return new Checkpoints(r.stdout.trim(), base);
  }

  private git(args: string[], o: { input?: string | Buffer; env?: Record<string, string>; buffer?: boolean; timeout?: number } = {}) {
    const r = spawnSync("git", args, {
      cwd: this.root,
      env: o.env ? { ...this.env, ...o.env } : this.env,
      input: o.input,
      timeout: o.timeout ?? 20000,
      maxBuffer: 256 * 1024 * 1024,
      stdio: ["pipe", "pipe", "pipe"],
    });
    return { ok: r.status === 0, out: r.stdout as Buffer, err: r.stderr?.toString() ?? "" };
  }

  private text(args: string[], o: Parameters<Checkpoints["git"]>[1] = {}): string | null {
    const r = this.git(args, o);
    return r.ok ? r.out.toString("utf8").trim() : null;
  }

  /** Untracked, not ignored files over BIG_FILE: left out of a snapshot. */
  private bigUntracked(): string[] {
    const r = this.git(["ls-files", "-o", "--exclude-standard", "-z"]);
    if (!r.ok) return [];
    const big: string[] = [];
    for (const f of r.out.toString("utf8").split("\0").slice(0, 50000)) {
      if (!f) continue;
      try {
        if (lstatSync(join(this.root, f)).size > BIG_FILE) big.push(f);
      } catch {
        // gone
      }
      if (big.length >= 200) break;
    }
    return big;
  }

  /** The tree object of the working tree as it is now (temporary index; nothing visible changes). */
  snapshotTree(): string | null {
    const dir = mkdtempSync(join(tmpdir(), "eri-ck-"));
    try {
      const idx = { GIT_INDEX_FILE: join(dir, "index") };
      if (this.text(["rev-parse", "--verify", "-q", "HEAD"]) !== null) this.git(["read-tree", "HEAD"], { env: idx });
      const spec = ["add", "-A", "--", ".", ...this.bigUntracked().map((f) => `:(exclude,literal)${f}`)];
      if (!this.git(spec, { env: idx, timeout: 60000 }).ok) return null;
      return this.text(["write-tree"], { env: idx });
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }

  list(session: string): Checkpoint[] {
    const out = this.text(["for-each-ref", "--format=%(refname)%09%(objectname)%09%(committerdate:unix)%09%(subject)", `${REF_ROOT}/${session}/`]);
    if (!out) return [];
    const cps: Checkpoint[] = [];
    for (const line of out.split("\n")) {
      const [ref, commit, time, ...subject] = line.split("\t");
      const n = Number(ref.split("/").pop());
      const tree = this.text(["rev-parse", `${commit}^{tree}`]);
      if (ref && tree && Number.isFinite(n)) cps.push({ ref, n, commit, tree, time: Number(time) * 1000, label: subject.join("\t") });
    }
    return cps.sort((a, b) => a.n - b.n);
  }

  /** Snapshot now as checkpoint n+1 of `session`; null when nothing changed since the last one or git said no. */
  take(session: string, label: string, force = false): Checkpoint | null {
    const tree = this.snapshotTree();
    if (!tree) return null;
    const have = this.list(session);
    const last = have.at(-1);
    if (last && last.tree === tree && !force) return null;
    const who = { GIT_AUTHOR_NAME: "eri", GIT_AUTHOR_EMAIL: "eri@localhost", GIT_COMMITTER_NAME: "eri", GIT_COMMITTER_EMAIL: "eri@localhost" };
    const subject = label.replace(/\s+/g, " ").trim().slice(0, 80) || "(no text)";
    const commit = this.text(["commit-tree", tree, "-m", subject], { env: who });
    if (!commit) return null;
    const n = (last?.n ?? 0) + 1;
    const ref = `${REF_ROOT}/${session}/${n}`;
    if (!this.git(["update-ref", ref, commit]).ok) return null;
    return { ref, n, commit, tree, time: Date.now(), label: subject };
  }

  /** `diff --stat` and the changed paths between two trees. */
  diff(from: string, to: string): { stat: string; changes: { status: string; path: string }[] } {
    const stat = this.text(["diff", "--stat", "--no-ext-diff", "--no-textconv", "--no-renames", from, to]) ?? "";
    const names = this.git(["diff", "--name-status", "-z", "--no-ext-diff", "--no-textconv", "--no-renames", from, to]);
    const parts = names.ok ? names.out.toString("utf8").split("\0").filter(Boolean) : [];
    const changes: { status: string; path: string }[] = [];
    for (let i = 0; i + 1 < parts.length; i += 2) changes.push({ status: parts[i][0], path: parts[i + 1] });
    return { stat, changes };
  }

  /** Put the files that differ between `to` (the target snapshot) and `current` back as in `to`. Returns what was done. */
  restore(to: string, current: string): { written: string[]; removed: string[]; skipped: string[] } {
    const { changes } = this.diff(to, current);
    const written: string[] = [];
    const removed: string[] = [];
    const skipped: string[] = [];
    const rootDir = resolve(this.root);
    for (const c of changes) {
      const abs = resolve(rootDir, c.path);
      const parts = c.path.split("/");
      if (c.path.startsWith("/") || parts.includes("..") || parts.includes(".git") || (abs !== rootDir && !abs.startsWith(rootDir + sep))) {
        skipped.push(c.path);
        continue;
      }
      try {
        const inTo = this.git(["ls-tree", "-z", to, "--", c.path]);
        const line = inTo.ok ? inTo.out.toString("utf8").split("\0")[0] : "";
        if (!line) {
          // created since the snapshot: remove it
          try {
            if (lstatSync(abs).isFile() || lstatSync(abs).isSymbolicLink()) {
              unlinkSync(abs);
              removed.push(c.path);
            }
          } catch {
            // already gone
          }
          continue;
        }
        const m = /^(\d+) (\w+) ([0-9a-f]+)\t/.exec(line);
        if (!m || m[2] !== "blob") {
          skipped.push(c.path); // a submodule or a tree: not ours to touch
          continue;
        }
        const blob = this.git(["cat-file", "blob", m[3]]);
        if (!blob.ok) {
          skipped.push(c.path);
          continue;
        }
        mkdirSync(dirname(abs), { recursive: true });
        try {
          unlinkSync(abs);
        } catch {
          // not there
        }
        if (m[1] === "120000") symlinkSync(blob.out.toString("utf8"), abs);
        else {
          writeFileSync(abs, blob.out);
          chmodSync(abs, m[1] === "100755" ? 0o755 : 0o644);
        }
        written.push(c.path);
      } catch {
        skipped.push(c.path);
      }
    }
    return { written, removed, skipped };
  }

  /** Forget this session's oldest checkpoints beyond MAX_PER_SESSION, and every session's beyond KEEP_DAYS. */
  prune(session: string, now = Date.now()): number {
    const all = this.text(["for-each-ref", "--format=%(refname)%09%(committerdate:unix)", `${REF_ROOT}/`]);
    if (!all) return 0;
    let gone = 0;
    const mine: string[] = [];
    for (const line of all.split("\n")) {
      const [ref, t] = line.split("\t");
      if (now - Number(t) * 1000 > KEEP_DAYS * 86400_000) gone += this.git(["update-ref", "-d", ref]).ok ? 1 : 0;
      else if (ref.startsWith(`${REF_ROOT}/${session}/`)) mine.push(ref);
    }
    mine.sort((a, b) => Number(a.split("/").pop()) - Number(b.split("/").pop()));
    for (const ref of mine.slice(0, Math.max(0, mine.length - MAX_PER_SESSION))) gone += this.git(["update-ref", "-d", ref]).ok ? 1 : 0;
    return gone;
  }
}

const S = {
  it: {
    notGit: "Non è una cartella git: niente checkpoint.",
    none: "Nessun checkpoint in questa sessione (si crea uno prima di ogni tuo messaggio, se i file sono cambiati).",
    undoDesc: "Riporta i file a prima dell'ultimo turno (/undo N: N turni indietro)",
    listDesc: "Elenca i checkpoint dei file di questa sessione",
    badN: "Uso: /undo [N] con N tra 1 e {max}.",
    nothing: "Niente da annullare: i file sono già come allora.",
    confirm: "Riportare i file a prima del turno «{label}»?\n\n{stat}\n\nI file creati dopo vengono cancellati; i file ignorati da git non si toccano.",
    done: "Fatto: {w} file riscritti, {r} cancellati{s}. /undo di nuovo annulla anche questo.",
    skipped: ", {n} saltati",
    cancelled: "Annullato: nessun file toccato.",
    row: "{n}. {time} · {files} file · {label}",
    cap: "dopo il turno",
  },
  en: {
    notGit: "Not a git folder: no checkpoints.",
    none: "No checkpoints in this session (one is taken before each of your messages, when files changed).",
    undoDesc: "Put the files back as before the last turn (/undo N: N turns back)",
    listDesc: "List this session's file checkpoints",
    badN: "Usage: /undo [N] with N from 1 to {max}.",
    nothing: "Nothing to undo: the files are already as they were.",
    confirm: "Put the files back as before the turn «{label}»?\n\n{stat}\n\nFiles created since are deleted; files git ignores are left alone.",
    done: "Done: {w} files rewritten, {r} deleted{s}. /undo again undoes this too.",
    skipped: ", {n} skipped",
    cancelled: "Cancelled: no file touched.",
    row: "{n}. {time} · {files} files · {label}",
    cap: "after the turn",
  },
} as const;
const fill = (s: string, p: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (_, k: string) => String(p[k] ?? ""));

export function installCheckpoints(pi: ExtensionAPI, o: { lang: Lang; env?: NodeJS.ProcessEnv }): void {
  const s = S[o.lang];
  const env = o.env ?? process.env;
  if (env.ERI_NO_CHECKPOINTS === "1") return;
  let cps: Checkpoints | null = null;
  let session = "";

  const open = (ctx: { cwd: string; sessionManager?: { getSessionId?: () => string } }): Checkpoints | null => {
    if (!cps) {
      cps = Checkpoints.open(ctx.cwd, env);
      session = (ctx.sessionManager?.getSessionId?.() ?? `p${process.pid}`).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 40) || `p${process.pid}`;
    }
    return cps;
  };

  pi.on("session_start", (_e, ctx) => {
    cps = null;
    const c = open(ctx as never);
    if (c) {
      try {
        c.prune(session);
      } catch {
        // housekeeping only
      }
    }
  });

  pi.on("before_agent_start", (e, ctx) => {
    try {
      const c = open(ctx as never);
      if (c) c.take(session, (e as { prompt?: string }).prompt ?? "");
    } catch {
      // a failed snapshot never stops the turn
    }
    return undefined;
  });

  pi.registerCommand("checkpoints", {
    description: s.listDesc,
    handler: async (_a, ctx) => {
      const c = open(ctx as never);
      if (!c) return void ctx.ui.notify(s.notGit, "info");
      const list = c.list(session);
      if (!list.length) return void ctx.ui.notify(s.none, "info");
      const now = c.snapshotTree();
      const rows = list.map((k, i) => {
        const next = list[i + 1]?.tree ?? now ?? k.tree;
        return fill(s.row, { n: k.n, time: new Date(k.time).toLocaleString(), files: c.diff(k.tree, next).changes.length, label: k.label });
      });
      ctx.ui.notify(rows.join("\n"), "info");
    },
  });

  pi.registerCommand("undo", {
    description: s.undoDesc,
    handler: async (args, ctx) => {
      const c = open(ctx as never);
      if (!c) return void ctx.ui.notify(s.notGit, "info");
      const list = c.list(session);
      if (!list.length) return void ctx.ui.notify(s.none, "info");
      const want = args.trim() ? Number(args.trim()) : 1;
      if (!Number.isInteger(want) || want < 1 || want > list.length) return void ctx.ui.notify(fill(s.badN, { max: list.length }), "warning");
      const target = list[list.length - want];
      const now = c.snapshotTree();
      if (!now) return void ctx.ui.notify(s.notGit, "warning");
      const d = c.diff(target.tree, now);
      if (!d.changes.length) return void ctx.ui.notify(s.nothing, "info");
      if (!ctx.hasUI || !(await ctx.ui.confirm("/undo", fill(s.confirm, { label: target.label, stat: d.stat.slice(0, 3000) })))) return void ctx.ui.notify(s.cancelled, "info");
      c.take(session, `(before /undo) ${target.label}`, true); // so the undo itself can be undone
      const r = c.restore(target.tree, now);
      ctx.ui.notify(fill(s.done, { w: r.written.length, r: r.removed.length, s: r.skipped.length ? fill(s.skipped, { n: r.skipped.length }) : "" }), "info");
    },
  });
}

registerModule({ name: "checkpoints", phase: "guards", order: 10, install: ({ pi, lang, env }) => installCheckpoints(pi, { lang, env }) });
