// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The tool-call policy of ERI Code, in TypeScript: allow, ask or deny
 * (plan §4 «Policy e approvazioni»; ADR 0005: capability, not autonomy).
 *
 * A port of `code-runner/code_runner/policy.py` (`Policy._decide`), with the
 * same rules (`policy/rules.json`, kept equal to the Python defaults by a
 * pytest) and the same test vectors (`policy/golden.jsonl`, run by this
 * package's tests AND by code-runner's pytest): one matrix for the sandbox
 * and for a person's own machine.
 *
 * Differences of the LOCAL runtime (the `eri` CLI), set by `PolicyConfig`:
 * the workspace is the current directory, the agent directory is eri's own
 * (`~/.eri/agent`, where the token lives), and a write outside the workspace
 * asks instead of being refused (on a laptop the person may want it; in the
 * sandbox there is nothing outside to write). The machine has the internet,
 * so the full-access rules apply (network tools, installs: external).
 *
 * String matching is defence in depth, not a boundary: the agent controls
 * the shell. What makes the local run safe is the approval itself.
 *
 * Paths of the file tools are judged twice: as written and where the
 * filesystem actually leads (`real`, symlinks followed). A link inside the
 * project to a directory outside it, or to the agent directory, gets the
 * decision of its destination.
 */
import { readlinkSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { posix } from "node:path";
import { relaxedAllow, type ClassicParams } from "./classic.ts";
import { readonlyCommand } from "./readonly.ts";

interface Rule {
  pattern: string;
  reason: string;
  scope?: string;
}
/** The shared rules: `eri-pi/core/policy/rules.json` (also read by code-runner's tests). */
export const RULES = createRequire(import.meta.url)("../policy/rules.json") as { deny: Rule[]; ask: Rule[]; ask_full_access: Rule[] };

export type Scope = "workspace" | "external" | "destructive";
export type Action = "allow" | "ask" | "deny";

export interface Decision {
  action: Action;
  reason: string;
  /** ask only: workspace (Auto approves by itself) | destructive | external (always asked). */
  scope: Scope;
  /** ask only: never auto-approved (exfiltration guard). */
  noAuto?: boolean;
}

export interface PolicyConfig {
  workspace: string;
  writableExtra?: string[];
  /** The agent's configuration directory: credentials, never readable by the agent. */
  agentDir: string;
  /** Spellings of the agent dir a bash command may use (regex sources). */
  agentDirRefs?: string[];
  fullAccess: boolean;
  /** What a write outside the workspace gets: the sandbox refuses it, a local run asks. */
  writeOutside: "deny" | "ask";
  /**
   * Local run: the deny list (docker, sudo, ssh…) asks instead, and is never
   * approved by a mode (Auto, Bypass) — on the person's own machine these are
   * ordinary tools, but each one only with a yes. The sandbox refuses them.
   */
  denyAsAsk?: boolean;
  /**
   * Follow symlinks to judge where a path really leads (default true). Off for
   * the canonical `/c/…` form of Windows paths (winpath.ts): the filesystem
   * does not know them, so there is nothing to resolve.
   */
  resolveLinks?: boolean;
}

const allow = (): Decision => ({ action: "allow", reason: "", scope: "external" });
const deny = (reason: string): Decision => ({ action: "deny", reason, scope: "external" });
const ask = (reason: string, scope: Scope = "external", noAuto = false): Decision => ({ action: "ask", reason, scope, ...(noAuto ? { noAuto } : {}) });

const GIT_REMOTE_RX = /\bgit\b[^;&|]*\b(push|pull|fetch|clone|remote|submodule)\b/;
/**
 * The system's secret store, read or written by the model: its output would land in the transcript (SPEC §777). Not in
 * rules.json: only a local `eri` has a keychain, the runner's sandbox has none, so there is nothing to keep equal.
 */
const KEYCHAIN_RX = /\bsecurity\s+(?:-\S+\s+)*(?:find-(?:generic|internet)-password|dump-keychain|export|import|add-(?:generic|internet)-password|delete-(?:generic|internet)-password|unlock-keychain|-i|--interactive)\b|\bsecurity\s+-i\b|\bsecret-tool\s+(?:lookup|search|store|clear)\b|\bkwallet-query\b|\bgnome-keyring-query\b|\bcmdkey\b|\bCredentialManager\b/i;
const GIT_STASH_PUSH_RX = /\bgit\s+stash\s+push\b/;
const GIT_PUSH_RX = /\bgit\b[^;&|]*\bpush\b/;
const RM_RX = /(?:^|[;&|(]\s*|\s)rm\s+([^;&|]*)/g;

const AGENT_SECRET_NAMES = ["models.json", "settings.json", "mcp-adapter.json", "gitconfig", "pip.conf", "npmrc", ".netrc", ".git-credentials", ".git-creds", ".npmrc"];
const AGENT_READ_SAFE = ["AGENTS.md", "INDEX.md", "SKILL.md"];
const AGENT_SKILLS_SUBDIR = "eri-skills";

const WEB_READ_TOOLS = ["web_search", "fetch_content", "source_check", "get_search_content", "todo", "ask_user_question", "list_peers", "board_plan", "board_add", "board_done", "board_block", "board_note", "board_status"];
// a search query / URL travels to a third party (V2-C2: web_search was missing)
const EGRESS_TOOLS = ["fetch_content", "source_check", "web_search", "get_search_content"];
// `git fetch|pull [options] [remote [branch...]]` and nothing else: the port
// of code-runner `autorules.git_fetch_only` (no shell syntax, no URL, no
// transport, only options that change what is fetched or how it is merged)
const FETCH_OPTS = new Set([
  "--all", "--prune", "-p", "--prune-tags", "-P", "--tags", "-t", "--no-tags", "-n", "--quiet", "-q",
  "--verbose", "-v", "--progress", "--no-progress", "--unshallow", "--update-shallow", "--force", "-f",
  "--ff-only", "--ff", "--no-ff", "--no-rebase",
  "--no-edit", "--stat", "--no-stat", "--set-upstream", "--dry-run", "--keep", "-k", "--append", "-a",
  "--multiple", "--jobs", "-j", "--depth", "--deepen", "--shallow-since",
]);
const FETCH_VALUE_RX = /^--(depth|deepen|jobs|shallow-since)=[A-Za-z0-9:._-]{1,40}$/;
const FETCH_NAME_RX = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$/;
const FETCH_TAKES_VALUE = new Set(["--jobs", "-j", "--depth", "--deepen", "--shallow-since"]);
const SHELL_META = new Set(";&|`$()<>\n\\'\"*?[]{}~!#".split(""));

/**
 * «Provably local» bash for the exfiltration guard (port of code-runner
 * `policy.local_only`, V2-C2). After a private read only commands the
 * read-only classifier proves only read, plus plain file operations with
 * validated arguments, run without a tap; anything that executes workspace code
 * (an interpreter, a script, a build tool, `./x`, `tar`…) asks.
 */
const LOCAL_FLAGS: Record<string, string> = { mkdir: "pv", touch: "", mv: "fnv", cp: "fnvpRra", rm: "rRfv" };
const SEQ_OPS = new Set(["&&", ";", "||", "|"]);
const LOCAL_BAD_CHARS = new Set("\n$`<>\\*?[]{}~!".split(""));
const shQuote = (w: string): string => (/^[A-Za-z0-9_@%+=:,./-]+$/.test(w) ? w : `'${w.replace(/'/g, `'"'"'`)}'`);

/** `shlex` with `punctuation_chars`: words, and each run of `();<>|&` unquoted as its own token. */
function shellSegments(s: string): string[][] | null {
  const toks: string[] = [];
  let cur = "";
  let has = false;
  let punct = "";
  const flush = () => { if (has) toks.push(cur); cur = ""; has = false; };
  const flushP = () => { if (punct) toks.push(punct); punct = ""; };
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (c === "'" || c === '"') {
      flushP();
      const j = s.indexOf(c, i + 1);
      if (j < 0) return null;
      cur += s.slice(i + 1, j);
      has = true;
      i = j;
    } else if (/\s/.test(c)) {
      flush(); flushP();
    } else if ("();<>|&".includes(c)) {
      flush();
      punct += c;
    } else {
      flushP();
      cur += c;
      has = true;
    }
  }
  flush(); flushP();
  const out: string[][] = [[]];
  for (const t of toks) {
    if ([...t].every((ch) => "();<>|&".includes(ch))) out.push([t], []);
    else out[out.length - 1].push(t);
  }
  return out.filter((x) => x.length);
}

function localSimple(seg: string[], workspace: string): boolean {
  if (seg[0] === "git" || seg[0] === "cd") return false; // hooks/config of a repository run code
  if (readonlyCommand(seg.map(shQuote).join(" "))) return true;
  const prog = seg[0];
  const args = seg.slice(1);
  const allowed = LOCAL_FLAGS[prog];
  if (allowed === undefined) return false;
  if (args.some((a) => a.split("/").includes(".git") || a.endsWith(".git") || a.split("/").includes(".."))) return false;
  if (args.some((a) => !a.startsWith("-") && a.startsWith("/") && ![workspace, "/tmp"].some((r) => { const n = posix.normalize(a); return n === r || n.startsWith(r + "/"); }))) return false;
  const pos: string[] = [];
  for (const a of args) {
    if (a === "--" || (a.startsWith("-") && a.length > 1)) {
      if (a === "--" || allowed === "" || !new RegExp(`^-[${allowed}]+$`).test(a)) return false;
    } else pos.push(a);
  }
  return pos.length >= (prog === "mv" || prog === "cp" ? 2 : 1);
}

export function localOnly(cmd: string, workspace = "/work"): boolean {
  const c = String(cmd ?? "");
  if (c.trim() && c.length <= 2000 && !/\bgit\b/.test(c) && readonlyCommand(c)) return true;
  if (!c.trim() || c.length > 2000 || [...c].some((ch) => LOCAL_BAD_CHARS.has(ch))) return false;
  const segs = shellSegments(c);
  if (!segs || !segs.length) return false;
  let expectCmd = true;
  for (const seg of segs) {
    if (seg.length === 1 && SEQ_OPS.has(seg[0])) {
      if (expectCmd) return false;
      expectCmd = true;
      continue;
    }
    if (seg.length === 1 && [...seg[0]].every((ch) => "();<>|&".includes(ch))) return false;
    if (!localSimple(seg, workspace)) return false;
    expectCmd = false;
  }
  return !expectCmd;
}

export function gitFetchOnly(cmd: string): boolean {
  if (!cmd || [...cmd].some((c) => SHELL_META.has(c))) return false;
  const w = cmd.trim().split(/\s+/);
  if (w.length < 2 || w[0] !== "git" || (w[1] !== "fetch" && w[1] !== "pull")) return false;
  let pending = false;
  for (const a of w.slice(2)) {
    if (pending) {
      if (!/^[A-Za-z0-9:._-]{1,40}$/.test(a)) return false;
      pending = false;
      continue;
    }
    if (a.startsWith("-")) {
      if (FETCH_TAKES_VALUE.has(a)) { pending = true; continue; }
      if (!FETCH_OPTS.has(a) && !FETCH_VALUE_RX.test(a)) return false;
      continue;
    }
    if (!FETCH_NAME_RX.test(a) || a.includes("..") || a.includes(":") || a.includes("@")) return false;
  }
  return !pending;
}

/**
 * `gh <noun> view|list|diff|checks|status [simple args]` and nothing else: the
 * read-only half of the forge CLI, which a person's own machine would otherwise
 * ask about every single time (`gh pr view`, `gh run list`…). No shell syntax,
 * no `gh api`, no `--web`, no quoted or templated argument.
 */
const GH_READ_RX = /^gh\s+(pr|issue|run|release|workflow|repo|label|cache|ruleset)\s+(view|list|diff|checks|status)(?:\s|$)/;
const GH_ARG_RX = /^[A-Za-z0-9_.\/#:=,@+-]+$/;
export function ghReadOnly(cmd: string): boolean {
  if (!cmd || [...cmd].some((c) => SHELL_META.has(c))) return false;
  const w = cmd.trim().split(/\s+/);
  if (!GH_READ_RX.test(cmd.trim())) return false;
  return w.every((a) => GH_ARG_RX.test(a)) && !w.some((a) => a === "--web" || a === "-w" || a.startsWith("--web="));
}

const EGRESS_REASONS = [
  "network tool",
  "inline interpreter code",
  "one-shot package runner",
  "network/package via python",
  "package install",
  "git remote operation",
  "git push (performed by the runner)",
  "forge CLI",
  "package publish",
];
const ASK_TOOLS: Record<string, string> = {
  "pi-worker": "autonomous child agent",
  "pi-worker-search": "web child agent",
  "pi-worker-fetch": "web child agent",
  "pi-worker-docs": "docs child agent",
  agent_send: "mesh message to another agent",
  agent_request: "mesh request to another agent",
};
export const GRAPH_TOOLS = ["graph_query", "graph_explain", "graph_affected", "graph_path", "graph_report", "graph_repos", "coding_sessions", "graph_architecture", "docs_search", "docs_read", "docs_open"];
export const HOST_TOOLS = ["host_ls", "host_read", "host_write", "host_exec"];

const MCP_GATEWAY = "mcp";
const MCP_SERVERS = ["eri-brain", "eri-coding", "agentmemory", "context7", "codegraph"];
const PRIVATE_MCP_SERVERS = ["eri-brain", "eri-coding", "agentmemory"];
const MCP_READ_VERBS = new Set(
  "search list get query explain path affected recall verify timeline profile audit diagnose frontier next feed sessions report repos health commits lookup history patterns relations ask explore where how read status instructions describe resolve".split(" "),
);
const MCP_WRITE_VERBS = new Set(
  "add create update delete remove drop write set put log save send share install auth exec run act merge push clear reset cancel trigger tag lease heal consolidate crystallize promote snapshot start stop sync connect".split(" "),
);
const MCP_WRITE_ACTIONS = ["install", "auth-start", "auth-complete"];
const MCP_READ_ACTIONS = ["search", "describe", "status", "instructions", "list"];

/** POSIX `os.path.normpath`: no trailing slash, `.` for empty. */
export function normpath(p: string): string {
  if (!p) return ".";
  const n = posix.normalize(p);
  return n.length > 1 && n.endsWith("/") ? n.slice(0, -1) : n;
}

/**
 * POSIX shell words (`shlex.split`): quotes and backslashes. Null when the
 * line cannot be split (an open quote): the caller then asks.
 */
export function shellWords(s: string): string[] | null {
  const out: string[] = [];
  let cur = "";
  let has = false;
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (c === "'") {
      const j = s.indexOf("'", i + 1);
      if (j < 0) return null;
      cur += s.slice(i + 1, j);
      has = true;
      i = j + 1;
    } else if (c === '"') {
      i++;
      for (;;) {
        if (i >= s.length) return null;
        const d = s[i];
        if (d === '"') break;
        if (d === "\\" && i + 1 < s.length && '\\"$`\n'.includes(s[i + 1])) {
          cur += s[i + 1];
          i += 2;
          continue;
        }
        cur += d;
        i++;
      }
      has = true;
      i++;
    } else if (c === "\\") {
      if (i + 1 >= s.length) return null;
      cur += s[i + 1];
      has = true;
      i += 2;
    } else if (/\s/.test(c)) {
      if (has) out.push(cur);
      cur = "";
      has = false;
      i++;
    } else {
      cur += c;
      has = true;
      i++;
    }
  }
  if (has) out.push(cur);
  return out;
}

export class Policy {
  private readonly deny: [RegExp, string][];
  private readonly ask: [RegExp, string, Scope][];
  private readonly workspace: string;
  private readonly writable: string[];
  private readonly agentDirRefRx: RegExp;
  private readonly c: PolicyConfig;
  private readonly realWritable: string[];
  private readonly realAgentDir: string;

  constructor(c: PolicyConfig) {
    this.c = c;
    this.deny = RULES.deny.map((r) => [new RegExp(r.pattern), r.reason]);
    const rules = c.fullAccess ? RULES.ask_full_access : RULES.ask;
    this.ask = rules.map((r) => [new RegExp(r.pattern), r.reason, r.scope as Scope]);
    this.workspace = c.workspace.replace(/\/+$/, "") || "/";
    this.writable = [this.workspace, ...(c.writableExtra ?? ["/tmp"]).map((x) => x.replace(/\/+$/, ""))];
    const refs = c.agentDirRefs ?? [escapeRx(c.agentDir)];
    this.agentDirRefRx = new RegExp(`(?:${refs.join("|")})\\b`);
    this.realWritable = this.writable.map((r) => this.real(r));
    this.realAgentDir = this.real(c.agentDir);
  }

  /**
   * Where `p` really leads: the longest existing prefix with its symlinks
   * resolved (a dangling link is followed to its target), the rest appended.
   * A path with nothing on disk stays as written.
   */
  private real(p: string): string {
    if (this.c.resolveLinks === false) return this.abs(p);
    let head = this.abs(p);
    const tail: string[] = [];
    for (let hops = 0; hops < 40; hops++) {
      try {
        return normpath(posix.join(realpathSync(head), ...tail.slice().reverse()));
      } catch {
        try {
          head = normpath(posix.resolve(posix.dirname(head), readlinkSync(head)));
          continue;
        } catch {
          // not a link: try the parent
        }
        const up = posix.dirname(head);
        if (up === head) break;
        tail.push(posix.basename(head));
        head = up;
      }
    }
    return this.abs(p);
  }

  private static under(n: string, roots: string[]): boolean {
    return roots.some((r) => n === r || n.startsWith(`${r === "/" ? "" : r}/`));
  }

  private abs(p: string): string {
    return normpath(p.startsWith("/") ? p : posix.join(this.workspace, p));
  }

  /** Inside the writable roots, as written AND at its real destination. */
  private writablePath(p: string): boolean {
    return Policy.under(this.abs(p), this.writable) && Policy.under(this.real(p), this.realWritable);
  }

  private rmOutside(cmd: string): boolean {
    for (const m of cmd.matchAll(RM_RX)) {
      const args = shellWords(m[1]);
      if (args === null) return true;
      for (const a of args) {
        if (a.startsWith("-")) continue;
        if (a.includes("$") || a.includes("`") || a.startsWith("~")) return true;
        const n = this.abs(a);
        if (n === "/" || n === this.workspace || !this.writablePath(n)) return true;
      }
    }
    return false;
  }

  private inAgentDir(p: string): boolean {
    if (!p) return false;
    return Policy.under(this.abs(p), [this.c.agentDir]) || Policy.under(this.real(p), [this.realAgentDir]);
  }

  private secretPath(p: string): boolean {
    if (!p) return false;
    const isSecret = (n: string, dir: string) => {
      if (!n.startsWith(`${dir}/`)) return false;
      const b = posix.basename(n).toLowerCase();
      return /(?<![a-z0-9])token(?![a-z0-9])/.test(b) || AGENT_SECRET_NAMES.map((x) => x.toLowerCase()).includes(b);
    };
    return isSecret(this.abs(p), this.c.agentDir) || isSecret(this.real(p), this.realAgentDir);
  }

  private mcpToolPart(tool: string): string | null {
    if (tool === MCP_GATEWAY || tool.startsWith("mcp__")) return null;
    for (const pref of MCP_SERVERS) {
      for (const sep of ["_", "__"]) {
        if (tool.startsWith(pref + sep)) return tool.slice(pref.length + sep.length);
      }
    }
    return null;
  }

  private isMcp(tool: string): boolean {
    return tool === MCP_GATEWAY || tool.startsWith("mcp__") || this.mcpToolPart(tool) !== null;
  }

  private static mcpRead(name: string): boolean {
    const segs = String(name || "").toLowerCase().split(/[_-]+/).filter(Boolean);
    if (segs.some((s) => MCP_WRITE_VERBS.has(s))) return false;
    return segs.some((s) => MCP_READ_VERBS.has(s));
  }

  private mcpCall(name: string): Decision {
    return Policy.mcpRead(name) ? allow() : ask(`MCP write: ${name || "unknown tool"}`);
  }

  private mcpDecision(tool: string, a: Record<string, unknown>): Decision {
    if (tool === MCP_GATEWAY) {
      const t = String(a.tool ?? "");
      if (t) return this.mcpCall(t);
      const action = String(a.action ?? "");
      if (MCP_WRITE_ACTIONS.includes(action)) return ask(`mcp ${action}`);
      if (MCP_READ_ACTIONS.includes(action) || !action) return allow();
      return ask(`mcp unknown action: ${action}`);
    }
    if (tool.startsWith("mcp__")) {
      const t = String(a.tool ?? "");
      if (!t) return ask("mcp namespace call (no tool name)");
      return this.mcpCall(t);
    }
    return this.mcpCall(this.mcpToolPart(tool) ?? "");
  }

  private mcpServer(tool: string, a: Record<string, unknown>): string {
    if (tool === MCP_GATEWAY || tool.startsWith("mcp__")) {
      const t = String(a.tool ?? "");
      if (!t) return "";
      const srv = String(a.server ?? "") || (tool.startsWith("mcp__") ? tool.slice(5) : "");
      if (srv) return srv;
      for (const pref of MCP_SERVERS) if (t.startsWith(`${pref}_`)) return pref;
      return "?";
    }
    for (const pref of MCP_SERVERS) if (tool.startsWith(`${pref}_`)) return pref;
    return "";
  }

  /** The call returns the owner's private data (SPEC §83.2). */
  readsPrivate(tool: string, args: Record<string, unknown> | null | undefined): boolean {
    if (tool.startsWith("host_")) return true;
    if (!this.isMcp(tool)) return false;
    const srv = this.mcpServer(tool, args ?? {});
    return !!srv && (PRIVATE_MCP_SERVERS.includes(srv) || !MCP_SERVERS.includes(srv));
  }

  decide(tool: string, args: Record<string, unknown> | null | undefined, privateRead = false): Decision {
    const d = this.decideBase(tool, args ?? {});
    // a person's own machine: reading a pull request or a CI run is no reason to interrupt (never after private data was read)
    if (this.c.denyAsAsk && tool === "bash" && d.action === "ask" && d.reason === "forge CLI" && !privateRead && ghReadOnly(String((args ?? {}).command ?? ""))) return allow();
    if (this.c.fullAccess && privateRead && d.action !== "deny") {
      const why = "this session has read private data (exfiltration guard)";
      if (EGRESS_TOOLS.includes(tool)) return ask(`${tool}: ${why}`, "external", true);
      // a plain `git fetch|pull` only downloads: it keeps its normal decision (SPEC §97.2)
      if (tool === "bash" && d.reason === "git remote operation" && gitFetchOnly(String((args ?? {}).command ?? ""))) return d;
      if (tool === "bash" && d.action === "ask" && EGRESS_REASONS.includes(d.reason)) return ask(`${d.reason}: ${why}`, "external", true);
      const cmd = String((args ?? {}).command ?? "");
      if (tool === "bash" && cmd.trim() && !localOnly(cmd, this.c.workspace)) {
        return ask(`${d.action === "ask" ? d.reason : "shell command that may reach the network"}: ${why}`, "external", true);
      }
    }
    return d;
  }

  private decideBase(tool: string, args: Record<string, unknown>): Decision {
    const p = String(args.path ?? args.file_path ?? "");
    if (tool === "write" || tool === "edit") {
      // the agent dir holds the token, the settings and the hooks: never writable by the model, even when the
      // workspace (a home directory) contains it
      if (p && this.writablePath(p) && this.inAgentDir(p)) return deny("protected agent configuration directory");
      if (!p || !this.writablePath(p)) {
        if (this.c.writeOutside === "ask" && p && !this.inAgentDir(p)) return ask(`${tool} outside the workspace`);
        return deny(`${tool} outside the workspace`);
      }
      if (`/${normpath(p).replace(/^\/+/, "")}/`.includes("/.git/")) return deny("direct writes into .git");
      return allow();
    }
    if (p && this.secretPath(p)) return deny("credential file (agent dir)");
    if (tool !== "bash") {
      if (WEB_READ_TOOLS.includes(tool)) return allow();
      if (tool in ASK_TOOLS) return ask(ASK_TOOLS[tool]);
      if (this.isMcp(tool)) return this.mcpDecision(tool, args);
      if (["read", "grep", "find", "ls"].includes(tool)) return this.readTool(tool, p);
      // SPEC §193: the advisor only reads the transcript; the person turned it on and picked its API model
      if (tool === "advisor") return allow();
      if (GRAPH_TOOLS.includes(tool) || HOST_TOOLS.includes(tool)) return allow();
      if (this.c.fullAccess) return ask(`unrecognised tool: ${tool}`);
      return allow();
    }
    const cmd = String(args.command ?? "");
    for (const [rx, why] of this.deny) if (rx.test(cmd)) return this.c.denyAsAsk ? ask(why, "external", true) : deny(why);
    if (this.agentDirRefRx.test(cmd)) return deny("protected agent configuration directory");
    if (KEYCHAIN_RX.test(cmd)) return deny("system keychain (API keys)");
    if (this.rmOutside(cmd)) return ask("delete outside the workspace");
    if (this.c.fullAccess && GIT_PUSH_RX.test(cmd) && !GIT_STASH_PUSH_RX.test(cmd)) {
      return ask(this.c.writeOutside === "deny" ? "git push (performed by the runner)" : "git push");
    }
    if (GIT_REMOTE_RX.test(cmd) && !GIT_STASH_PUSH_RX.test(cmd)) return ask("git remote operation");
    for (const [rx, why, scope] of this.ask) if (rx.test(cmd)) return ask(why, scope);
    return allow();
  }

  private readTool(tool: string, p: string): Decision {
    if (tool === "grep" && this.inAgentDir(p)) return deny("protected agent configuration directory");
    if (tool === "read") {
      if (p && this.inAgentDir(p)) {
        const n = this.abs(p);
        const rel = Policy.under(n, [this.c.agentDir]) ? posix.relative(this.c.agentDir, n) : posix.relative(this.realAgentDir, this.real(p));
        // the Windows layer hands over lower-cased paths: its file names compare without case
        const r = this.c.resolveLinks === false ? rel.toLowerCase() : rel;
        const safe = this.c.resolveLinks === false ? AGENT_READ_SAFE.map((x) => x.toLowerCase()) : AGENT_READ_SAFE;
        if (safe.includes(r) || r.startsWith(`${AGENT_SKILLS_SUBDIR}/`)) return allow();
        return deny("agent configuration file");
      }
      if (p && !this.writablePath(p) && this.c.fullAccess) return ask("read outside the workspace");
    }
    return allow();
  }
}

function escapeRx(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

// ── permission modes (SPEC §25.17) ───────────────────────────────────────────

export type PermissionMode = "ask" | "auto" | "plan" | "bypass";
export const PERMISSION_MODES: PermissionMode[] = ["ask", "auto", "plan", "bypass"];

/** SPEC §580: the ONLY tools a turn started from the web may call (and only when the policy allows them outright). */
export const REMOTE_TURN_TOOLS: readonly string[] = ["read", "grep", "find", "ls"];

const READ_TOOLS = ["read", "grep", "find", "ls", "advisor", ...GRAPH_TOOLS, ...WEB_READ_TOOLS.filter((t) => !EGRESS_TOOLS.includes(t))];

/**
 * What the person is asked, given the policy's decision and the mode:
 *  - ask (default): the policy as is;
 *  - auto: workspace-scoped asks pass by themselves (destructive and external still ask);
 *  - plan: read-only — reads pass, edits are refused, a shell command passes
 *    only when the read-only classifier (readonly.ts, ADR 0004) proves it only
 *    reads; any other command asks;
 *  - bypass: every ask passes; the deny list still holds.
 * An ask marked `noAuto` (exfiltration guard, a local deny-list match) is
 * asked in every mode.
 */
export function applyMode(d: Decision, mode: PermissionMode, tool: string, input?: Record<string, unknown> | null, classic?: ClassicParams): Decision {
  if (d.action === "deny") return d;
  // SPEC §856: in ask and plan-after-approval modes a plain GET to a known host and a read-only forge CLI do not ask (what ERI Code's Classic does too)
  if (classic && (mode === "ask" || mode === "auto") && relaxedAllow(d, tool, input, classic)) return allow();
  if (mode === "plan") {
    // a command that only reads: never an ask marked noAuto (dangerous list, exfiltration guard) and never one of the host tools
    if (tool === "bash" && !d.noAuto && readonlyCommand(String((input ?? {}).command ?? ""))) return allow();
    if (tool === "write" || tool === "edit") return deny("Plan mode: read-only, switch the mode to change files (Shift+Tab, /access)");
    if (READ_TOOLS.includes(tool) || (d.action === "allow" && tool !== "bash" && !tool.startsWith("host_"))) return d;
    return d.action === "ask" ? d : ask("Plan mode: a command (read-only mode)", "workspace");
  }
  if (d.action !== "ask") return d;
  if (d.noAuto) return d;
  if (mode === "bypass") return allow();
  if (mode === "auto" && d.scope === "workspace") return allow();
  return d;
}
