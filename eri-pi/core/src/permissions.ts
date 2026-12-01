// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Permissions that outlive the session: «always allow `npm test` in this
 * project», «never touch `.env`». The shared policy (policy.ts) decides
 * allow / ask / deny; these rules only change what happens to an ASK, and
 * only ever towards a yes the person gave in writing, or towards a no.
 *
 * Where they live (never in the workspace, which the agent can write):
 *   <agentDir>/permissions.json   { allow: [...], deny: [...], projects: { "<project root>": { allow, deny } } }
 * The agent directory is protected from the agent's own file tools and shell
 * (policy.ts), so a model or a cloned repository cannot grant itself a rule.
 * `<workspace>/.eri/permissions.json` is read for `deny` always (a repository can ask to be stricter), and for `allow`
 * ONLY with the flag on and the person's approval of that exact content (project-rules.ts, SPEC §804).
 *
 * Rule syntax (the one of Claude Code's settings, so it is familiar):
 *   Bash(npm test:*)   the command starts with these words (`:*` or a trailing ` *`)
 *   Bash(git status)   exactly this command
 *   Read(/abs/dir/**)  the file tools read/grep/find/ls under that tree (`~` and relative paths allowed)
 *   Edit(/abs/dir/**)  edit/write under that tree
 *   mcp(tool_name)     an MCP tool by name; a bare tool name (`web_search`) matches every call of it
 * A prefix rule never matches a command with shell syntax (`;`, `&`, `|`,
 * backticks, `$`, parentheses, redirections, newlines): `npm test && curl …`
 * is not `npm test`.
 *
 * What a persisted yes can NOT do: override the deny list or any ask marked
 * `noAuto` (dangerous commands, the exfiltration guard), nor anything in a
 * turn started from the web. Those are filtered by the caller (approvals.ts).
 */
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, posix } from "node:path";
import type { Decision } from "./policy.ts";
import { gitInfo } from "./project.ts";
import { projectRulesState, REPO_PERMISSIONS_REL } from "./project-rules.ts";

export const PERMISSIONS_FILE = "permissions.json";

interface RuleSet {
  allow: string[];
  deny: string[];
}
interface Store extends RuleSet {
  projects: Record<string, RuleSet>;
}

export interface ParsedRule {
  kind: "bash-exact" | "bash-prefix" | "read" | "edit" | "tool";
  /** bash: the words; read/edit: the absolute directory or file; tool: the tool name (lower case). */
  value: string;
  /** read/edit: the rule covers the whole tree below `value`. */
  tree?: boolean;
  /** tool: the MCP call's own tool name, when the rule names one. */
  arg?: string;
}

const RULE_RX = /^([A-Za-z_][\w-]*)(?:\((.*)\))?$/s;
// shell syntax that could chain or substitute another command after an approved prefix
const CHAIN_RX = /[;&|`$()<>\n\r\\]/;

/** `Bash(npm test:*)` and its siblings, or null when the text is not a rule. */
export function parseRule(text: string): ParsedRule | null {
  const m = RULE_RX.exec(text.trim());
  if (!m) return null;
  const name = m[1].toLowerCase();
  const arg = m[2]?.trim();
  if (name === "bash") {
    if (!arg) return null;
    const prefix = /^(.*?)(?::\*|\s\*)$/s.exec(arg);
    const words = (prefix ? prefix[1] : arg).trim().split(/\s+/).join(" ");
    if (!words || CHAIN_RX.test(words)) return null;
    return { kind: prefix ? "bash-prefix" : "bash-exact", value: words };
  }
  if (name === "read" || name === "edit") {
    if (!arg) return null;
    const tree = /(?:\/\*\*|\/\*)$/.test(arg);
    const path = arg.replace(/\/\*\*?$/, "");
    if (!path || path.includes("*")) return null;
    return { kind: name, value: path, tree };
  }
  if (name === "mcp") return arg ? { kind: "tool", value: "mcp", arg: arg.toLowerCase() } : { kind: "tool", value: "mcp" };
  return { kind: "tool", value: name };
}

export function formatRule(r: ParsedRule): string {
  switch (r.kind) {
    case "bash-exact":
      return `Bash(${r.value})`;
    case "bash-prefix":
      return `Bash(${r.value}:*)`;
    case "read":
      return `Read(${r.value}${r.tree ? "/**" : ""})`;
    case "edit":
      return `Edit(${r.value}${r.tree ? "/**" : ""})`;
    default:
      return r.arg ? `${r.value}(${r.arg})` : r.value;
  }
}

export interface MatchEnv {
  workspace: string;
  home: string;
}

function absPath(p: string, env: MatchEnv): string {
  let q = p;
  if (q === "~" || q.startsWith("~/")) q = posix.join(env.home, q.slice(1));
  return posix.normalize(q.startsWith("/") ? q : posix.join(env.workspace, q)).replace(/(.)\/+$/, "$1");
}

/** Does `rule` cover this tool call? */
export function ruleMatches(rule: ParsedRule, tool: string, input: Record<string, unknown>, env: MatchEnv, strict = true): boolean {
  const t = tool.toLowerCase();
  switch (rule.kind) {
    case "bash-exact":
    case "bash-prefix": {
      if (t !== "bash") return false;
      const cmd = String(input.command ?? "").trim();
      if (!cmd) return false;
      const hit = (c: string) => {
        const words = c.trim().split(/\s+/).join(" ");
        return rule.kind === "bash-exact" ? words === rule.value : words === rule.value || words.startsWith(`${rule.value} `);
      };
      // an allow never covers shell syntax; a deny covers any command of a chain (`ls; rm x` hits `Bash(rm:*)`)
      if (strict) return !CHAIN_RX.test(cmd) && hit(cmd);
      return cmd.split(/&&|\|\||[;&|\n\r`()]|\$\(/).some(hit);
    }
    case "read":
    case "edit": {
      const tools = rule.kind === "read" ? ["read", "grep", "find", "ls"] : ["edit", "write"];
      if (!tools.includes(t)) return false;
      const raw = String(input.path ?? input.file_path ?? "");
      if (!raw) return false;
      const p = absPath(raw, env);
      if (p.split("/").includes("..")) return false;
      const root = absPath(rule.value, env);
      return p === root || (rule.tree === true && p.startsWith(`${root === "/" ? "" : root}/`));
    }
    default: {
      if (rule.value !== "mcp") return t === rule.value; // `web_search`, `task`: a tool by its own name
      // the MCP gateway's call, or a direct `server_tool` registration
      const inner = String(input.tool ?? "").toLowerCase();
      return rule.arg === undefined ? t === "mcp" : (t === "mcp" && inner === rule.arg) || t === rule.arg;
    }
  }
}

function readJson(path: string): unknown {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return null;
  }
}

const strs = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);
const obj = (v: unknown): Record<string, unknown> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {});

function cleanSet(v: unknown): RuleSet {
  const o = obj(v);
  return { allow: strs(o.allow), deny: strs(o.deny) };
}

/** The project a workspace belongs to: its git root, else the directory. */
export function projectRoot(workspace: string): string {
  return gitInfo(workspace)?.root ?? workspace;
}

export interface Scope {
  /** "user": every project; "project": this one. */
  where: "user" | "project";
  /** The project root (for where = "project"). */
  root: string;
}

export class Permissions {
  readonly file: string;
  private cache: { mtime: number; store: Store } | null = null;
  private projectDeny: { path: string; mtime: number; deny: string[] } | null = null;
  private projectAllow: { stamp: string; allow: string[] } | null = null;

  readonly dir: string;
  private readonly env: MatchEnv;

  constructor(dir: string, env: MatchEnv) {
    this.dir = dir;
    this.env = env;
    this.file = join(dir, PERMISSIONS_FILE);
  }

  private load(): Store {
    let mtime = -1;
    try {
      mtime = statSync(this.file).mtimeMs;
    } catch {
      // no file yet
    }
    if (this.cache && this.cache.mtime === mtime) return this.cache.store;
    const raw = obj(mtime >= 0 ? readJson(this.file) : null);
    const projects: Record<string, RuleSet> = {};
    for (const [k, v] of Object.entries(obj(raw.projects))) projects[k] = cleanSet(v);
    const store: Store = { ...cleanSet(raw), projects };
    this.cache = { mtime, store };
    return store;
  }

  private root(): string {
    return projectRoot(this.env.workspace);
  }

  /** The repository's own wishes: deny rules only. */
  private repoDeny(): string[] {
    const path = join(this.root(), ".eri", PERMISSIONS_FILE);
    let mtime = -1;
    try {
      mtime = statSync(path).mtimeMs;
    } catch {
      // none
    }
    if (this.projectDeny && this.projectDeny.path === path && this.projectDeny.mtime === mtime) return this.projectDeny.deny;
    const deny = mtime >= 0 ? strs(obj(readJson(path)).deny) : [];
    this.projectDeny = { path, mtime, deny };
    return deny;
  }

  /** The repository's shared ALLOW rules: only with the flag on and the person's approval of this exact content (project-rules.ts). */
  private repoAllow(): string[] {
    const key = (p: string) => {
      try {
        return statSync(p).mtimeMs;
      } catch {
        return -1;
      }
    };
    const root = this.root();
    const stamp = `${root}:${key(join(root, REPO_PERMISSIONS_REL))}:${key(join(this.dir, "permission-trust.json"))}:${key(this.file)}:${process.env.ERI_PROJECT_PERMISSIONS ?? ""}`;
    if (this.projectAllow && this.projectAllow.stamp === stamp) return this.projectAllow.allow;
    const st = projectRulesState(this.dir, root);
    const allow = st.state === "trusted" ? st.allow : [];
    this.projectAllow = { stamp, allow };
    return allow;
  }

  /** Every rule in force for this project, with where it came from. */
  list(): { rule: string; list: "allow" | "deny"; origin: "user" | "project" | "repo" }[] {
    const s = this.load();
    const p = s.projects[this.root()] ?? { allow: [], deny: [] };
    return [
      ...s.deny.map((rule) => ({ rule, list: "deny" as const, origin: "user" as const })),
      ...p.deny.map((rule) => ({ rule, list: "deny" as const, origin: "project" as const })),
      ...this.repoDeny().map((rule) => ({ rule, list: "deny" as const, origin: "repo" as const })),
      ...s.allow.map((rule) => ({ rule, list: "allow" as const, origin: "user" as const })),
      ...p.allow.map((rule) => ({ rule, list: "allow" as const, origin: "project" as const })),
      ...this.repoAllow().map((rule) => ({ rule, list: "allow" as const, origin: "repo" as const })),
    ];
  }

  private first(list: "allow" | "deny", tool: string, input: Record<string, unknown>): string | null {
    for (const e of this.list()) {
      if (e.list !== list) continue;
      const r = parseRule(e.rule);
      if (r && ruleMatches(r, tool, input, this.env, list === "allow")) return e.rule;
    }
    return null;
  }

  /** The deny rule that covers this call, if any. */
  denied(tool: string, input: Record<string, unknown>): string | null {
    return this.first("deny", tool, input);
  }

  /** The allow rule that covers this call, if any. */
  allowed(tool: string, input: Record<string, unknown>): string | null {
    return this.first("allow", tool, input);
  }

  add(list: "allow" | "deny", rule: string, where: Scope["where"]): "added" | "exists" | "invalid" {
    const parsed = parseRule(rule);
    if (!parsed) return "invalid";
    const norm = formatRule(parsed);
    const s = this.load();
    const target = where === "user" ? s : (s.projects[this.root()] ??= { allow: [], deny: [] });
    if (target[list].includes(norm)) return "exists";
    target[list].push(norm);
    this.save(s);
    return "added";
  }

  remove(rule: string): boolean {
    const norm = (() => {
      const p = parseRule(rule);
      return p ? formatRule(p) : rule;
    })();
    const s = this.load();
    let hit = false;
    for (const set of [s, ...Object.values(s.projects)]) {
      for (const l of ["allow", "deny"] as const) {
        const i = set[l].indexOf(norm);
        if (i >= 0) {
          set[l].splice(i, 1);
          hit = true;
        }
      }
    }
    if (hit) this.save(s);
    return hit;
  }

  private save(s: Store): void {
    const projects = Object.fromEntries(Object.entries(s.projects).filter(([, v]) => v.allow.length || v.deny.length));
    const keep = (obj(readJson(this.file)) as { projectRules?: unknown }).projectRules;
    const out = { ...(keep === undefined ? {} : { projectRules: keep }), allow: s.allow, deny: s.deny, projects };
    mkdirSync(this.dir, { recursive: true, mode: 0o700 });
    const tmp = `${this.file}.${process.pid}.tmp`;
    writeFileSync(tmp, `${JSON.stringify(out, null, 2)}\n`, { mode: 0o600 });
    chmodSync(tmp, 0o600);
    renameSync(tmp, this.file);
    this.cache = null;
  }
}

// reasons where a prefix would be far too wide: only the exact command is offered
const EXACT_ONLY = new Set(["inline interpreter code", "network tool", "network/package via python", "delete outside the workspace"]);

/**
 * The rule «always» would save for this ask, or null when «always» is not
 * offered (a destructive step, a call no mode approves, a tool with no
 * useful scope).
 */
export function suggestRule(tool: string, input: Record<string, unknown>, d: Decision, env: MatchEnv): string | null {
  if (d.action !== "ask" || d.noAuto || d.scope === "destructive") return null;
  if (tool === "bash") {
    const cmd = String(input.command ?? "").trim();
    if (!cmd || CHAIN_RX.test(cmd)) return null;
    const words = cmd.split(/\s+/);
    if (EXACT_ONLY.has(d.reason)) return `Bash(${words.join(" ")})`;
    const n = words.length > 1 && /^[A-Za-z][\w:-]*$/.test(words[1]) ? 2 : 1;
    return words.length <= n ? `Bash(${words.join(" ")})` : `Bash(${words.slice(0, n).join(" ")}:*)`;
  }
  if (["write", "edit", "read", "grep", "find", "ls"].includes(tool)) {
    const raw = String(input.path ?? input.file_path ?? "");
    if (!raw) return null;
    const p = absPath(raw, env);
    if (p.split("/").includes("..")) return null;
    const kind = tool === "write" || tool === "edit" ? "Edit" : "Read";
    const dir = posix.dirname(p);
    return dir === "/" || dir === env.home ? `${kind}(${p})` : `${kind}(${dir}/**)`;
  }
  if (tool === "mcp") {
    const inner = String(input.tool ?? "");
    return inner ? `mcp(${inner})` : null;
  }
  return /^[A-Za-z_][\w-]*$/.test(tool) ? tool : null;
}

export function defaultHome(env: NodeJS.ProcessEnv): string {
  return env.HOME || env.USERPROFILE || homedir();
}

/** Is there anything at all to read? (cheap check for `/permissions`). */
export function hasPermissionsFile(dir: string): boolean {
  return existsSync(join(dir, PERMISSIONS_FILE));
}
