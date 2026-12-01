// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The session board (SPEC §779), TypeScript twin of `code-runner/code_runner/board.py`.
 *
 * A pure model: the board is a plain object, the clock and the card ids are injected, errors are
 * `BoardError` with a contract code. Both implementations replay `core/policy/board_golden.jsonl`
 * (`policy/gen_board_golden.py` writes it from the Python side), so a rule changed on one side only
 * fails on both. Rank is the position in `cards`. Nothing starts by itself: `state = running` is set
 * only by the person's `run` / `resume` op.
 */

import { createHash } from "node:crypto";

export const MAX_CARDS = 60;
export const MAX_TITLE = 120;
export const MAX_PROMPT = 8 * 1024;
export const MAX_BOARD_BYTES = 256 * 1024;
export const MAX_OPS = 20;
export const MAX_RESULT = 600;
export const MAX_REASON = 300;
export const MAX_STEPS_KEPT = 5;
export const MAX_FILES = 50;
export const MAX_LEDGER = 1200;
export const AGENT_ADD_CAP = 30;

export const COLUMNS = ["todo", "doing", "verify", "done", "blocked"] as const;
export type Column = (typeof COLUMNS)[number];
export type BoardState = "idle" | "running" | "paused" | "done";
const PRIORITIES = ["low", "normal", "high"];
const SOURCES = ["user", "agent", "openspec", "import"];
const VIEW_SOURCES = ["openspec", "import"]; // shown on the board, never run by the driver (a projection, a mirror)
const VERIFY_KINDS = ["none", "project_check"];
export const BLOCK_REASONS = ["approval", "denied", "expired", "failed", "interrupted", "budget", "dependency", "stopped"];
export const OPS = ["add", "edit", "move", "deps", "run", "pause", "resume", "stop", "skip", "retry", "approve", "delegate", "review_each", "subagents"];
const UNAVAILABLE_OPS: string[] = []; // B1 refused `delegate` and `subagents`; both exist since B2
export const MAX_SUBAGENTS = 4;
export const DEFAULT_SUBAGENTS = 2;
const DEFAULT_MAX_STEPS = 40;
const DEFAULT_WALL_S = 20 * 60;
export const RESUME_NOTE = "You were interrupted while working on this card. Check what you already did (files, git status) before repeating any step.";

export interface Card {
  id: string;
  n: number;
  title: string;
  prompt: string;
  column: Column;
  rank: number;
  priority: string;
  deps: string[];
  source: string;
  executor: { kind: string; where: string; model?: string; packet?: string };
  context: string;
  parallel_ok: boolean;
  verify: { kind: string };
  limits: { max_steps: number; wall_s: number };
  blocked: { reason: string; text: string } | null;
  started_at: number | null;
  elapsed_s: number;
  attempts: number;
  steps: { t: number; text: string }[];
  files: { path: string; op: string }[];
  links: { kind: string; ref: string }[];
  test: { state: string; summary: string };
  result: string;
  skipped: boolean;
  created_at: number;
}
export interface Board {
  rev: number;
  state: BoardState;
  running_card: string | null;
  review_each: boolean;
  subagents: { on: boolean; cap: number };
  delegations: Record<string, boolean>;
  cards: Card[];
  created_by: string;
  only: string | null;
  pause_now: boolean;
  stop: string | null;
  stop_continue: boolean;
}
export type Op = Record<string, unknown> & { op?: string };

export class BoardError extends Error {
  code: string;
  detail: string;
  constructor(code: string, detail = "") {
    super(detail || code);
    this.code = code;
    this.detail = detail;
  }
}

export const clip = (s: unknown, n: number): string => String(s ?? "").split(/\s+/).filter(Boolean).join(" ").slice(0, n);

const SECRET =
  /(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abp]-[A-Za-z0-9-]{10,}|bearer\s+[A-Za-z0-9._~+/=-]{16,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+|(?:password|passwd|secret|token|api[_-]?key)\s*[=:]\s*\S{6,})/gi;
export const redact = (s: unknown): string => String(s ?? "").replace(SECRET, "***");

export function newBoard(createdBy = ""): Board {
  return { rev: 0, state: "idle", running_card: null, review_each: false, subagents: { on: false, cap: DEFAULT_SUBAGENTS }, delegations: {}, cards: [], created_by: createdBy, only: null, pause_now: false, stop: null, stop_continue: false };
}

function blankCard(id: string, n: number, title: string, prompt: string, source: string, now: number): Card {
  return {
    id, n, title, prompt, column: "todo", rank: 0, priority: "normal", deps: [], source,
    executor: { kind: "session", where: "here" }, context: "shared", parallel_ok: false,
    verify: { kind: "none" }, limits: { max_steps: DEFAULT_MAX_STEPS, wall_s: DEFAULT_WALL_S },
    blocked: null, started_at: null, elapsed_s: 0, attempts: 0, steps: [], files: [], links: [],
    test: { state: "none", summary: "" }, result: "", skipped: false, created_at: now,
  };
}

export function find(b: Board, id: string): Card {
  const c = b.cards.find((x) => x.id === id);
  if (!c) throw new BoardError("board.bad_op", `no card '${id}'`);
  return c;
}
const renumber = (b: Board) => b.cards.forEach((c, i) => (c.rank = i));
const sizeCheck = (b: Board) => {
  if (JSON.stringify(b).length > MAX_BOARD_BYTES) throw new BoardError("board.too_big", "the board is over 256 KiB");
};

function text(op: Op, key: string, limit: number, required = false): string | null {
  if (op[key] === undefined || op[key] === null) {
    if (required) throw new BoardError("board.bad_op", `${key} is required`);
    return null;
  }
  let v = String(op[key]);
  if (key === "title") {
    v = v.split(/\s+/).filter(Boolean).join(" ");
    if (required && !v) throw new BoardError("board.bad_op", "title is required");
  }
  if (key === "prompt" ? Buffer.byteLength(v, "utf8") > limit : v.length > limit) throw new BoardError("board.too_big", `${key} is over ${limit}`);
  return v;
}

function cycle(b: Board, id: string, deps: string[]): boolean {
  const by = new Map(b.cards.map((c) => [c.id, c]));
  const seen = new Set<string>();
  const stack = [...deps];
  while (stack.length) {
    const d = stack.pop() as string;
    if (d === id) return true;
    if (seen.has(d)) continue;
    seen.add(d);
    stack.push(...(by.get(d)?.deps ?? []));
  }
  return false;
}

function validateVerify(v: unknown): { kind: string } {
  const kind = v && typeof v === "object" ? (v as { kind?: string }).kind : undefined;
  if (!kind || !VERIFY_KINDS.includes(kind)) throw new BoardError("board.bad_op", `verify.kind must be one of ${VERIFY_KINDS.join(", ")}`);
  return { kind };
}

function validateLimits(lim: unknown): Partial<Card["limits"]> {
  if (!lim || typeof lim !== "object" || Array.isArray(lim)) throw new BoardError("board.bad_op", "limits must be an object");
  const out: Partial<Card["limits"]> = {};
  for (const [k, lo, hi] of [["max_steps", 1, 400], ["wall_s", 30, 6 * 3600]] as const) {
    if (k in (lim as object)) {
      const v = Math.trunc(Number((lim as Record<string, unknown>)[k]));
      if (!Number.isFinite(v)) throw new BoardError("board.bad_op", `limits.${k} must be a number`);
      out[k] = Math.max(lo, Math.min(hi, v));
    }
  }
  return out;
}

function move(b: Board, id: string, before?: string, after?: string): void {
  const card = find(b, id);
  const anchor = before || after;
  if (anchor === id) throw new BoardError("board.bad_op", "a card cannot move next to itself");
  find(b, anchor as string);
  b.cards.splice(b.cards.indexOf(card), 1);
  const i = b.cards.findIndex((c) => c.id === anchor);
  b.cards.splice(before ? i : i + 1, 0, card);
}

export function depsDone(b: Board, c: Card): boolean {
  const by = new Map(b.cards.map((x) => [x.id, x]));
  return c.deps.every((d) => by.get(d)?.column === "done");
}

function finishIfDone(b: Board): void {
  const real = b.cards.filter((c) => !VIEW_SOURCES.includes(c.source)); // a view never keeps the board open
  if (real.length && real.every((c) => c.column === "done") && !b.running_card) {
    b.state = "done";
    b.only = null;
  }
}

/** What `delegate` needs to know about the session: the models of its list (the egress claims). */
export interface BoardEnv {
  models?: Record<string, { cloud?: boolean; provider?: string }>;
  model?: string;
  private?: boolean;
  /** `CODE_SUBAGENTS` on the runner: the board has children, so a clean packet can be sent. */
  kids?: boolean;
}

export const providerOf = (model: string, entry?: { provider?: string }): string => String(entry?.provider || String(model).split("/")[0].split(":")[0]).slice(0, 60);

/**
 * §779.6 (F3): the ONLY thing a clean child receives: the card and the results of its dependencies (each at most 600
 * chars), redacted. The preview shows this text and the child is sent exactly this text. Twin of `board.clean_packet`.
 */
export function cleanPacket(b: Board, card: Card): string {
  const by = new Map(b.cards.map((c) => [c.id, c]));
  const deps = card.deps.map((d) => by.get(d)).filter((c): c is Card => !!c);
  const lines = [
    "You are a sub-agent with a clean context: you only have the task below and the results of the cards it depends on, nothing else from the session.",
    "", "# Task", clip(card.title, MAX_TITLE), redact(card.prompt), "", "# Results of the cards this task depends on",
    ...deps.map((d) => `- #${d.n} ${clip(redact(d.title), MAX_TITLE)}: ${clip(redact(d.result), MAX_RESULT)}`),
  ];
  if (!deps.length) lines.push("(none)");
  lines.push("", "Reply with the result as plain text: a short summary first, then the details.");
  return lines.join("\n");
}

export const packetHash = (packet: string): string => createHash("sha256").update(packet, "utf8").digest("hex").slice(0, 16);

function delegate(b: Board, card: Card, op: Op, env: BoardEnv): void {
  if (card.column !== "todo") throw new BoardError("board.bad_op", "only a card that has not started can be delegated");
  const to = op.to as string | null | undefined;
  const clean = !!op.clean;
  if (clean && !env.kids) throw new BoardError("board.unavailable", "a clean packet needs the board's sub-agents (CODE_SUBAGENTS)");
  if (to === null || to === undefined || to === "" || to === "session") {
    card.executor = { kind: "session", where: "here" };
    card.context = "shared";
    return;
  }
  const models = env.models ?? {};
  if (!(to in models) || to === env.model) throw new BoardError("board.bad_op", "that model is not in this session's list");
  const where = models[to]?.cloud ? "api" : "server";
  if (where === "api") {
    if (env.private) {
      if (!clean) throw new BoardError("board.private", "this session read private data: it is not sent to a cloud model");
      if (!op.confirm) throw new BoardError("board.preview_required", "show the clean packet first: it is what leaves");
      if (!depsDone(b, card)) throw new BoardError("board.bad_op", "the packet carries the results of the dependencies: they must be done");
      card.executor = { kind: "model", model: to, where, packet: packetHash(cleanPacket(b, card)) };
      card.context = "clean";
      return;
    }
    const prov = providerOf(to, models[to]);
    if (!b.delegations[prov]) {
      if (!op.confirm) throw new BoardError("board.preview_required", `show the preview of what leaves for ${prov} first`);
      b.delegations[prov] = true;
    }
  } else if (!op.confirm_swap) throw new BoardError("board.swap_required", "this model replaces the one loaded on the server: confirm it");
  card.executor = { kind: "model", model: to, where };
  card.context = clean ? "clean" : "shared";
}

export function applyOp(b: Board, op: Op, now: number, newId?: string | null, actor = "user", env: BoardEnv = {}): string[] {
  const kind = op && typeof op === "object" ? op.op : undefined;
  if (!kind || !OPS.includes(kind)) throw new BoardError("board.bad_op", `unknown op '${kind}'`);
  if (UNAVAILABLE_OPS.includes(kind)) throw new BoardError("board.unavailable", `${kind} is not available yet`);
  if (actor !== "user" && kind !== "add") throw new BoardError("board.bad_op", "the model may only add cards");
  const cards = b.cards;
  if (kind === "add") {
    if (cards.length >= MAX_CARDS) throw new BoardError("board.too_big", `at most ${MAX_CARDS} cards`);
    const title = text(op, "title", MAX_TITLE, true) as string;
    const prompt = text(op, "prompt", MAX_PROMPT) || title;
    const source = actor.startsWith("agent") ? "agent" : SOURCES.includes(op.source as string) ? (op.source as string) : "user";
    if (actor.startsWith("agent")) {
      // `agent`: one card that decomposes the work (+50 % of the board); `agent_plan`: the whole first plan
      const added = cards.filter((c) => c.source === "agent").length;
      if (added >= AGENT_ADD_CAP || (actor === "agent" && added + 1 > Math.max(3, Math.floor((cards.length - added) / 2)))) throw new BoardError("board.too_big", "the model may add at most +50 % of the board, 30 in all");
    }
    const n = Math.max(0, ...cards.map((c) => c.n)) + 1;
    const card = blankCard(newId || `c_${n}`, n, title, prompt, source, now);
    if (PRIORITIES.includes(op.priority as string)) card.priority = op.priority as string;
    if (cards.some((c) => c.id === card.id)) throw new BoardError("board.bad_op", "duplicate card id");
    if (op.after) {
      find(b, op.after as string);
      const i = cards.findIndex((c) => c.id === op.after);
      cards.splice(i + 1, 0, card);
    } else cards.push(card);
    renumber(b);
    sizeCheck(b);
    return [card.id];
  }
  if (kind === "review_each") {
    b.review_each = !!op.on;
    return [];
  }
  if (kind === "subagents") {
    const cap = Math.trunc(Number(op.cap ?? b.subagents.cap));
    if (!Number.isFinite(cap)) throw new BoardError("board.bad_op", "cap must be a number");
    b.subagents = { on: !!op.on, cap: Math.max(1, Math.min(MAX_SUBAGENTS, cap)) };
    return [];
  }
  if (kind === "pause") {
    if (b.state !== "running") throw new BoardError("board.bad_op", "the board is not running");
    b.state = "paused";
    b.pause_now = !!op.now;
    return b.running_card ? [b.running_card] : [];
  }
  if (kind === "run" || kind === "resume") {
    if (kind === "resume" && b.state !== "paused") throw new BoardError("board.bad_op", "the board is not paused");
    if (b.running_card && kind === "run") throw new BoardError("board.bad_op", "a card is already running");
    if (kind === "run" && !cards.some((c) => c.column === "todo")) throw new BoardError("board.bad_op", "no card to run");
    b.only = null;
    if (kind === "run" && op.card) {
      const c = find(b, op.card as string);
      if (c.column !== "todo" || VIEW_SOURCES.includes(c.source)) throw new BoardError("board.bad_op", "only a todo card of the board can be run");
      if (!depsDone(b, c)) throw new BoardError("board.bad_op", "the card's dependencies are not done");
      b.only = c.id;
    }
    b.state = "running";
    b.pause_now = false;
    b.stop = null;
    return [];
  }
  const card = find(b, String(op.card ?? ""));
  if (kind === "edit") {
    if (card.column !== "todo" && card.column !== "blocked") throw new BoardError("board.bad_op", "a running or done card cannot be edited");
    const t = text(op, "title", MAX_TITLE);
    if (t !== null) {
      if (!t.trim()) throw new BoardError("board.bad_op", "title is empty");
      card.title = t.split(/\s+/).filter(Boolean).join(" ");
    }
    const p = text(op, "prompt", MAX_PROMPT);
    if (p !== null) card.prompt = p;
    if (op.priority !== undefined && op.priority !== null) {
      if (!PRIORITIES.includes(op.priority as string)) throw new BoardError("board.bad_op", "bad priority");
      card.priority = op.priority as string;
    }
    if (op.parallel_ok !== undefined && op.parallel_ok !== null) card.parallel_ok = !!op.parallel_ok; // F3: a read-only card that may run beside another
    if (op.verify !== undefined && op.verify !== null) card.verify = validateVerify(op.verify);
    if (op.limits !== undefined && op.limits !== null) card.limits = { ...card.limits, ...validateLimits(op.limits) };
    sizeCheck(b);
    return [card.id];
  }
  if (kind === "move") {
    if (card.column === "doing") throw new BoardError("board.bad_op", "a running card cannot be moved");
    if (op.before || op.after) {
      move(b, card.id, op.before as string | undefined, op.after as string | undefined);
      renumber(b);
    } else if (op.column === "todo" && card.column === "blocked") {
      card.column = "todo";
      card.blocked = null;
    } else throw new BoardError("board.bad_op", "move needs before, after or column=todo of a blocked card");
    return [card.id];
  }
  if (kind === "deps") {
    const deps = (Array.isArray(op.deps) ? op.deps : []).map(String).slice(0, MAX_CARDS);
    for (const d of deps) find(b, d);
    if (deps.includes(card.id) || cycle(b, card.id, deps)) throw new BoardError("board.bad_op", "a dependency cycle");
    card.deps = [...new Set(deps)];
    return [card.id];
  }
  if (kind === "stop") {
    if (card.column !== "doing") throw new BoardError("board.bad_op", "only the running card can be stopped");
    b.stop = card.id;
    b.stop_continue = !!op.continue;
    return [card.id];
  }
  if (kind === "skip") {
    if (card.column !== "todo" && card.column !== "blocked") throw new BoardError("board.bad_op", "only a todo or blocked card can be skipped");
    card.column = "done";
    card.blocked = null;
    card.skipped = true;
    card.result = card.result || "skipped";
    finishIfDone(b);
    return [card.id];
  }
  if (kind === "retry") {
    if (card.column !== "blocked") throw new BoardError("board.bad_op", "only a blocked card can be retried");
    const note = clip(op.note, 600);
    if (note) card.prompt = `${card.prompt}\n\nNote: ${note}`.slice(0, MAX_PROMPT);
    if (card.blocked?.reason === "interrupted") card.prompt = `${card.prompt}\n\n${RESUME_NOTE}`.slice(0, MAX_PROMPT);
    card.column = "todo";
    card.blocked = null;
    return [card.id];
  }
  if (kind === "delegate") {
    delegate(b, card, op, env);
    return [card.id];
  }
  if (kind === "approve") {
    if (card.column !== "verify") throw new BoardError("board.bad_op", "only a card in verification can be approved");
    card.column = "done";
    finishIfDone(b);
    return [card.id];
  }
  throw new BoardError("board.bad_op", `unhandled op '${kind}'`);
}

/** All-or-nothing, one `rev` bump; `newIds` are handed to the `add` ops in order. */
export function applyOps(b: Board, rev: number, ops: Op[], now: number, newIds: string[] = [], actor = "user", env: BoardEnv = {}): string[] {
  if (rev !== b.rev) throw new BoardError("board.stale", "the board changed");
  if (!Array.isArray(ops) || !ops.length || ops.length > MAX_OPS) throw new BoardError("board.too_big", `between 1 and ${MAX_OPS} ops`);
  const work: Board = structuredClone(b);
  const ids = [...newIds];
  const changed: string[] = [];
  for (const op of ops) {
    const nid = op && typeof op === "object" && op.op === "add" && ids.length ? (ids.shift() as string) : null;
    for (const c of applyOp(work, op, now, nid, actor, env)) if (!changed.includes(c)) changed.push(c);
  }
  work.rev += 1;
  Object.assign(b, work);
  return changed;
}

export function nextCard(b: Board): string | null {
  if (b.state !== "running" || b.running_card) return null;
  if (b.cards.some((c) => c.column === "verify")) return null;
  for (const c of b.cards) {
    if (b.only && c.id !== b.only) continue;
    if (VIEW_SOURCES.includes(c.source)) continue;
    if (c.column === "todo" && depsDone(b, c)) return c.id;
  }
  return null;
}

export function start(b: Board, id: string, now: number): void {
  const c = find(b, id);
  if (b.state !== "running" || b.running_card || c.column !== "todo") throw new BoardError("board.bad_op", "this card cannot start now");
  Object.assign(c, { column: "doing", started_at: now, elapsed_s: 0, test: { state: "none", summary: "" }, steps: [], blocked: null });
  c.attempts += 1;
  b.running_card = id;
  b.rev += 1;
}

export function addStep(b: Board, id: string, t: string): void {
  const c = find(b, id);
  c.steps = [...c.steps, { t: c.steps.length + 1, text: clip(redact(t), 120) }].slice(-MAX_STEPS_KEPT);
}

export function addFile(b: Board, id: string, path: string, op = "edit"): void {
  const c = find(b, id);
  if (c.files.length < MAX_FILES && !c.files.some((f) => f.path === path)) c.files.push({ path: clip(path, 300), op: clip(op, 12) });
}

export function reportDone(b: Board, id: string, summary: string): void {
  const c = find(b, id);
  if (c.column !== "doing") throw new BoardError("board.bad_op", "the card is not running");
  c.column = "verify";
  c.result = clip(redact(summary), MAX_RESULT);
  b.rev += 1;
}

export function verifyResult(b: Board, id: string, ok: boolean | null, t = ""): void {
  const c = find(b, id);
  if (c.column !== "verify") throw new BoardError("board.bad_op", "the card is not in verification");
  b.running_card = null;
  if (ok === false) {
    c.test = { state: "failed", summary: clip(redact(t), 300) };
    c.column = "blocked";
    c.blocked = { reason: "failed", text: clip(redact(t.slice(-600)), MAX_REASON) };
    b.state = "paused";
  } else {
    c.test = { state: ok ? "passed" : "none", summary: clip(redact(t), 300) };
    if (!b.review_each) c.column = "done";
  }
  b.rev += 1;
  finishIfDone(b);
  if (b.only && b.state === "running") {
    b.only = null;
    b.state = "paused";
  }
}

export function block(b: Board, id: string, reason: string, t = "", pause = true): void {
  const c = find(b, id);
  if (!BLOCK_REASONS.includes(reason)) throw new BoardError("board.bad_op", `bad reason '${reason}'`);
  c.column = "blocked";
  c.blocked = { reason, text: clip(redact(t), MAX_REASON) };
  if (b.running_card === id) b.running_card = null;
  b.only = null;
  if (pause && b.state === "running") b.state = "paused";
  b.rev += 1;
}

export function backToTodo(b: Board, id: string): void {
  const c = find(b, id);
  c.column = "todo";
  c.attempts = Math.max(0, c.attempts - 1);
  if (b.running_card === id) b.running_card = null;
  b.pause_now = false;
  b.state = "paused";
  b.only = null;
  b.rev += 1;
}

export function recover(b: Board): boolean {
  let changed = false;
  for (const c of b.cards) {
    if (c.column === "doing") {
      c.column = "blocked";
      c.blocked = { reason: "interrupted", text: "interrupted by a restart" };
      changed = true;
    }
  }
  if (b.state === "running" || b.running_card || changed) {
    b.state = "paused";
    b.running_card = null;
    b.pause_now = false;
    b.stop = null;
    b.rev += 1;
    changed = true;
  }
  return changed;
}

export function settle(b: Board): void {
  if (b.state !== "running") return;
  b.state = "paused";
  finishIfDone(b);
  b.rev += 1;
}

export function ledger(b: Board): string {
  const out = b.cards.map((c) => `#${c.n} ${clip(c.title, 50)} [${c.column}]${c.result ? ` - ${clip(c.result, 60)}` : ""}`).join("\n");
  return out.length <= MAX_LEDGER ? out : `${out.slice(0, MAX_LEDGER - 1)}…`;
}

export const progress = (b: Board) => ({ done: b.cards.filter((c) => c.column === "done").length, total: b.cards.length });

export function delta(b: Board, changed: string[] = [], snapshot = false) {
  const ids = snapshot ? b.cards.map((c) => c.id) : changed;
  return {
    type: "board", rev: b.rev, state: b.state, running_card: b.running_card, review_each: b.review_each, subagents: b.subagents,
    cards: b.cards.filter((c) => ids.includes(c.id)), removed: [] as string[], order: b.cards.map((c) => c.id), progress: progress(b),
  };
}

export interface ProjectedTask { id: string; text: string; done?: boolean; current?: boolean }
export function fromTasks(b: Board, tasks: ProjectedTask[], now: number): boolean {
  let changed = false;
  const have = new Map(b.cards.filter((c) => c.source === "openspec").map((c) => [c.title, c]));
  for (const t of tasks) {
    const title = clip(`${t.id} ${t.text}`, MAX_TITLE);
    let c = have.get(title);
    if (!c) {
      if (b.cards.length >= MAX_CARDS) break;
      const n = Math.max(0, ...b.cards.map((x) => x.n)) + 1;
      c = blankCard(`o_${t.id}`, n, title, clip(t.text, 2000), "openspec", now);
      b.cards.push(c);
      changed = true;
    }
    const want: Column = t.done ? "done" : t.current ? "doing" : "todo";
    if (c.column !== want) {
      c.column = want;
      changed = true;
    }
  }
  if (changed) {
    renumber(b);
    b.rev += 1;
  }
  return changed;
}

export interface TodoItem { id: number; text: string; done: boolean }
/**
 * `todo` is an alias of the board (SPEC §779.1): with the board on, the model's checklist is mirrored as cards
 * `t_<id>` (source `import`: a VIEW, the driver never runs them, so the model's checklist cannot become a plan the
 * person did not ask for). Cards that moved on (running, verifying, blocked) are left alone; a cleared list removes the cards still `todo`/`done`. TypeScript only (the runner has no `todo`).
 */
export function syncTodos(b: Board, todos: readonly TodoItem[], now: number): boolean {
  let changed = false;
  const live = new Set(todos.map((t) => `t_${t.id}`));
  const before = b.cards.length;
  b.cards = b.cards.filter((c) => !c.id.startsWith("t_") || live.has(c.id) || (c.column !== "todo" && c.column !== "done"));
  if (b.cards.length !== before) changed = true;
  for (const t of todos) {
    const id = `t_${t.id}`;
    let c = b.cards.find((x) => x.id === id);
    if (!c) {
      if (b.cards.length >= MAX_CARDS) break;
      c = blankCard(id, Math.max(0, ...b.cards.map((x) => x.n)) + 1, clip(t.text, MAX_TITLE), clip(t.text, MAX_PROMPT), "import", now);
      b.cards.push(c);
      changed = true;
    }
    const want: Column = t.done ? "done" : "todo";
    if ((c.column === "todo" || c.column === "done") && c.column !== want) {
      c.column = want;
      changed = true;
    }
  }
  if (changed) {
    renumber(b);
    b.rev += 1;
  }
  return changed;
}
