// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Shared project permission rules (SPEC §804): `<project>/.eri/permissions.json` can carry `allow` rules that a team shares in the
 * repository («Bash(npm test:*)», «Edit(src/**)»), so that nobody taps «yes» for the same safe command on every machine.
 *
 * A repository that can grant itself permissions is the attack, so ALL of this is behind three locks, each of which must be open:
 *   1. the flag, OFF by default: `"projectRules": true` in `<agentDir>/permissions.json` (the protected agent directory) or
 *      `ERI_PROJECT_PERMISSIONS=1`;
 *   2. the person's explicit approval of THIS content: `/rules trust` shows the rules that would become active and asks; the approval
 *      stores the SHA-256 of the file (`<agentDir>/permission-trust.json`). Any change to the file (a `git pull`, a model's edit)
 *      switches the rules off until `/rules diff` and a new `/rules trust`. The text that was hashed is the text that is parsed;
 *   3. vetting: a rule that is too wide is refused even when approved (below).
 * What they can never do (same as every saved «always», approvals.ts): override the deny list, or any ask marked `noAuto`
 * (dangerous commands, the exfiltration guard), or act in a turn started from the web. They only turn an ASK into a yes.
 * `deny` rules of the repository keep working with no flag and no trust (a repository may be stricter, never looser).
 * Being trusted for agents or for hooks never trusts rules.
 *
 * The rule matcher itself is shared with ERI Code's runner: `policy/permission_rules_golden.jsonl` holds the scenarios both
 * `permissions.ts` and `code-runner/code_runner/permrules.py` must answer the same way.
 */
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join, posix, resolve } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { parseRule, projectRoot, type ParsedRule } from "./permissions.ts";
import { registerModule } from "./registry.ts";

export const PERMISSION_TRUST_FILE = "permission-trust.json";
// literal on purpose: permissions.ts imports this file, a shared constant would be read before it exists
const RULES_FILE = "permissions.json";
export const REPO_PERMISSIONS_REL = join(".eri", RULES_FILE);

// programs whose «prefix» rule would run anything (interpreters, shells, remote shells, privilege, wrappers) or reach the network
const WIDE = new Set(["sh", "bash", "zsh", "fish", "dash", "ksh", "python", "python3", "node", "deno", "bun", "perl", "ruby", "php", "lua", "eval", "exec", "env", "xargs", "sudo", "su", "doas", "nohup", "timeout", "time", "nice", "ssh", "scp", "sftp", "rsync", "curl", "wget", "nc", "ncat", "socat", "telnet", "ftp", "docker", "kubectl", "rm", "dd", "mkfs", "chmod", "chown", "kill", "pkill", "npx", "pnpx", "uvx", "pipx", "make", "find", "awk", "sed", "git", "gh"]);
// the one exception: the two commands of git that only read, which people really do repeat all day
const GIT_READ = new Set(["status", "diff", "log", "show", "branch", "blame", "ls-files"]);

export interface Vetted {
  ok: string[];
  rejected: Array<{ rule: string; why: string }>;
}

/** Which of the repository's `allow` rules may become active: Bash prefix/exact on narrow programs, Read/Edit inside the project. */
export function vetRepoAllow(rules: readonly string[], root: string): Vetted {
  const out: Vetted = { ok: [], rejected: [] };
  const base = resolve(root);
  for (const rule of rules) {
    const p: ParsedRule | null = parseRule(rule);
    if (!p) {
      out.rejected.push({ rule, why: "not a rule" });
      continue;
    }
    if (p.kind === "tool") {
      out.rejected.push({ rule, why: "tool and MCP rules are the person's to give" });
      continue;
    }
    if (p.kind === "read" || p.kind === "edit") {
      const abs = p.value.startsWith("/") ? posix.normalize(p.value) : posix.normalize(posix.join(base, p.value));
      if (p.value.startsWith("~") || p.value.split("/").includes("..") || !(abs === base || abs.startsWith(`${base}/`))) out.rejected.push({ rule, why: "outside the project" });
      else if (p.kind === "edit" && /(^|\/)(\.git|\.eri|\.claude|\.github)(\/|$)/.test(abs.slice(base.length))) out.rejected.push({ rule, why: "the project's own configuration" });
      else if (p.kind === "read" && /(^|\/)(\.env[^/]*|\.git\/config|id_[a-z0-9]+|[^/]*\.(pem|key|p12))$/.test(abs)) out.rejected.push({ rule, why: "secrets" });
      else out.ok.push(rule);
      continue;
    }
    const words = p.value.split(" ");
    const prog = words[0].split("/").pop() ?? "";
    const wide = WIDE.has(prog) && !(prog === "git" && GIT_READ.has(words[1] ?? ""));
    if (wide) out.rejected.push({ rule, why: `${prog} is too wide for a shared rule` });
    else if (p.kind === "bash-prefix" && words.length < 2 && !["ls", "pwd", "date", "whoami", "cat", "head", "tail", "wc", "echo", "grep", "rg", "jq"].includes(prog)) out.rejected.push({ rule, why: "name the sub-command (npm test, not npm)" });
    else out.ok.push(rule);
  }
  return out;
}

const sha = (s: string) => createHash("sha256").update(s).digest("hex");

interface Entry {
  hash: string;
  file: string;
}
function readTrust(agentDir: string): Record<string, Entry> {
  try {
    const j = JSON.parse(readFileSync(join(agentDir, PERMISSION_TRUST_FILE), "utf8")) as { folders?: Record<string, Entry> };
    return j.folders && typeof j.folders === "object" ? j.folders : {};
  } catch {
    return {};
  }
}
function writeTrust(agentDir: string, folders: Record<string, Entry>): void {
  const file = join(agentDir, PERMISSION_TRUST_FILE);
  mkdirSync(dirname(file), { recursive: true });
  const tmp = `${file}.tmp-${process.pid}`;
  writeFileSync(tmp, `${JSON.stringify({ folders }, null, 2)}\n`, { mode: 0o600 });
  renameSync(tmp, file);
}

/** Lock 1: the flag. */
export function projectRulesOn(agentDir: string, env: NodeJS.ProcessEnv = process.env): boolean {
  if (env.ERI_PROJECT_PERMISSIONS === "0") return false;
  if (env.ERI_PROJECT_PERMISSIONS === "1") return true;
  try {
    return (JSON.parse(readFileSync(join(agentDir, RULES_FILE), "utf8")) as { projectRules?: unknown }).projectRules === true;
  } catch {
    return false;
  }
}

export type RulesState = { state: "off" } | { state: "none" } | { state: "untrusted"; text: string } | { state: "changed"; text: string } | { state: "trusted"; text: string; allow: string[]; rejected: Vetted["rejected"] };

function allowOf(text: string): string[] | null {
  try {
    const a = (JSON.parse(text) as { allow?: unknown }).allow;
    return Array.isArray(a) ? a.filter((x): x is string => typeof x === "string").slice(0, 100) : [];
  } catch {
    return null;
  }
}

/** The state of the shared rules of `root` (the project root). The returned `allow` are the vetted, approved ones. */
export function projectRulesState(agentDir: string, root: string, env: NodeJS.ProcessEnv = process.env): RulesState {
  if (!projectRulesOn(agentDir, env)) return { state: "off" };
  const f = join(root, REPO_PERMISSIONS_REL);
  if (!existsSync(f)) return { state: "none" };
  let text: string;
  try {
    text = readFileSync(f, "utf8");
  } catch {
    return { state: "none" };
  }
  const entry = readTrust(agentDir)[resolve(root)];
  if (!entry) return { state: "untrusted", text };
  if (entry.hash !== sha(text)) return { state: "changed", text };
  const allow = allowOf(text);
  if (!allow) return { state: "none" };
  const v = vetRepoAllow(allow, root);
  return { state: "trusted", text, allow: v.ok, rejected: v.rejected };
}

/** Lock 2, after the person said yes: stores the hash of exactly `text`. */
export function trustProjectRules(agentDir: string, root: string, text: string): void {
  writeTrust(agentDir, { ...readTrust(agentDir), [resolve(root)]: { hash: sha(text), file: text } });
}

export function untrustProjectRules(agentDir: string, root: string): boolean {
  const t = readTrust(agentDir);
  if (!t[resolve(root)]) return false;
  delete t[resolve(root)];
  writeTrust(agentDir, t);
  return true;
}

/** What changed since the approval, as `- removed` / `+ added` lines of the allow lists. */
export function rulesDiff(agentDir: string, root: string): string {
  const old = readTrust(agentDir)[resolve(root)];
  const f = join(root, REPO_PERMISSIONS_REL);
  if (!old) return "";
  if (!existsSync(f)) return `${REPO_PERMISSIONS_REL}: removed`;
  const a = allowOf(old.file) ?? [];
  const b = allowOf(readFileSync(f, "utf8")) ?? [];
  return [...a.filter((x) => !b.includes(x)).map((x) => `- ${x}`), ...b.filter((x) => !a.includes(x)).map((x) => `+ ${x}`)].join("\n");
}

const T = {
  it: {
    desc: "Regole di permesso condivise del progetto: /rules [trust|untrust|diff]",
    off: "Regole di progetto condivise spente (di default). Si accendono con \"projectRules\": true in permissions.json o ERI_PROJECT_PERMISSIONS=1.",
    none: "Nessun .eri/permissions.json con regole in questo progetto.",
    untrusted: "Regole nel repository, NON approvate: {n} (non valgono). /rules trust per vederle e approvarle.",
    changed: "Le regole del repository sono cambiate dopo la tua approvazione: non valgono. /rules diff, poi /rules trust.",
    trusted: "Regole condivise attive ({n}):\n{rules}",
    rejected: "Rifiutate (troppo ampie): {list}",
    confirm: "Approvare queste regole di permesso del repository? Smettono di chiedere per questi comandi e file, in questo progetto. Restano esclusi i comandi pericolosi e la guardia di esfiltrazione.\n\n{rules}{rej}",
    approved: "Regole approvate ({n}). Valgono finché il file non cambia.",
    nothing: "Nessuna regola utilizzabile da approvare.",
    revoked: "Approvazione revocata.",
    notrust: "Nessuna approvazione da revocare.",
    needUi: "Serve un terminale per approvare.",
    nodiff: "Nessuna differenza (o nessuna approvazione).",
  },
  en: {
    desc: "Shared project permission rules: /rules [trust|untrust|diff]",
    off: "Shared project rules are off (the default). Turn them on with \"projectRules\": true in permissions.json or ERI_PROJECT_PERMISSIONS=1.",
    none: "No .eri/permissions.json with rules in this project.",
    untrusted: "Rules in the repository, NOT approved: {n} (they do not apply). /rules trust to see and approve them.",
    changed: "The repository's rules changed after you approved them: they do not apply. /rules diff, then /rules trust.",
    trusted: "Shared rules active ({n}):\n{rules}",
    rejected: "Refused (too wide): {list}",
    confirm: "Approve these permission rules from the repository? They stop the questions for these commands and files in this project. Dangerous commands and the exfiltration guard stay excluded.\n\n{rules}{rej}",
    approved: "Rules approved ({n}). They apply until the file changes.",
    nothing: "No usable rule to approve.",
    revoked: "Approval revoked.",
    notrust: "No approval to revoke.",
    needUi: "A terminal is needed to approve.",
    nodiff: "No difference (or nothing approved).",
  },
} as const;

export function installProjectRules(pi: ExtensionAPI, o: { lang: Lang; agentDir: string; env?: NodeJS.ProcessEnv }): void {
  const s = T[o.lang];
  const env = o.env ?? process.env;
  pi.registerCommand("rules", {
    description: s.desc,
    getArgumentCompletions: (prefix: string) => ["trust", "untrust", "diff"].filter((m) => m.startsWith(prefix)).map((m) => ({ value: m, label: m })),
    handler: async (args, ctx: ExtensionContext) => {
      const root = projectRoot(ctx.cwd);
      const st = projectRulesState(o.agentDir, root, env);
      const a = args.trim();
      if (st.state === "off") {
        ctx.ui.notify(s.off, "info");
        return;
      }
      if (a === "untrust") {
        ctx.ui.notify(untrustProjectRules(o.agentDir, root) ? s.revoked : s.notrust, "info");
        return;
      }
      if (a === "diff") {
        ctx.ui.notify(rulesDiff(o.agentDir, root) || s.nodiff, "info");
        return;
      }
      if (a === "trust") {
        if (st.state === "none") {
          ctx.ui.notify(s.none, "info");
          return;
        }
        if (ctx.mode !== "tui" || !ctx.hasUI) {
          ctx.ui.notify(s.needUi, "warning");
          return;
        }
        const text = st.state === "trusted" ? st.text : st.text;
        const allow = allowOf(text) ?? [];
        const v = vetRepoAllow(allow, root);
        if (!v.ok.length) {
          ctx.ui.notify(s.nothing, "warning");
          return;
        }
        const rej = v.rejected.length ? `\n\n${s.rejected.replace("{list}", v.rejected.map((r) => `${r.rule} (${r.why})`).join("; "))}` : "";
        const yes = await ctx.ui.confirm(s.desc, s.confirm.replace("{rules}", v.ok.map((r) => `  ${r}`).join("\n")).replace("{rej}", rej), { signal: ctx.signal });
        if (!yes) return;
        // the text the person saw is the text that is hashed: read again and compare before storing
        const now = projectRulesState(o.agentDir, root, env);
        if (now.state === "none" || now.state === "off" || now.text !== text) {
          ctx.ui.notify(s.changed, "warning");
          return;
        }
        trustProjectRules(o.agentDir, root, text);
        ctx.ui.notify(s.approved.replace("{n}", String(v.ok.length)), "info");
        return;
      }
      const msg =
        st.state === "none"
          ? s.none
          : st.state === "untrusted"
            ? s.untrusted.replace("{n}", String((allowOf(st.text) ?? []).length))
            : st.state === "changed"
              ? s.changed
              : `${s.trusted.replace("{n}", String(st.allow.length)).replace("{rules}", st.allow.map((r) => `  ${r}`).join("\n"))}${st.rejected.length ? `\n${s.rejected.replace("{list}", st.rejected.map((r) => `${r.rule} (${r.why})`).join("; "))}` : ""}`;
      ctx.ui.notify(msg, "info");
    },
  });
}

registerModule({ name: "project-rules", phase: "session", order: 60, install: ({ pi, lang, agentDir, env }) => installProjectRules(pi, { lang, agentDir, env }) });
