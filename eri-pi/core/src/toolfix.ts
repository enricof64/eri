// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Tool calls the model wrote as TEXT (port of brain-assist/assist/toolcall_text.py).
 *
 * Qwen-family models emit calls as markup that the server's parser normally turns
 * into structured `tool_calls`:
 *     <tool_call><function=NAME><parameter=KEY>VALUE</parameter></function></tool_call>
 * or, Hermes style, `<tool_call>{"name": …, "arguments": {…}}</tool_call>`.
 * When the parser misses it, Pi shows the markup as the answer and nothing runs.
 * This extension rewrites the finished assistant message: complete calls of tools
 * that ARE active become real `toolCall` blocks (they still go through the policy
 * and the approvals like any other call); an unknown tool or a call cut by the
 * token limit is never run and never shown as an answer.
 *
 * Pi 1.3.0 already repairs malformed JSON strings, fails every call of a message
 * that stopped on `length`, and validates/coerces arguments against the schema
 * (verified in node_modules, 2026-11-30): this file covers only the text markup.
 *
 * Shared vectors with the Python implementation: policy/toolcall_golden.jsonl.
 */
import { registerModule } from "./registry.ts";
import { randomBytes } from "node:crypto";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const MARKERS = ["<tool_call>", "<function="] as const;

const BLOCK = /<tool_call>\s*([\s\S]*?)\s*<\/tool_call>/g;
const FUNC = /<function=([^>\s]+)\s*>([\s\S]*?)<\/function>/g;
const PARAM = /<parameter=([^>\s]+)\s*>([\s\S]*?)<\/parameter>/g;

export type Props = Record<string, { type?: string } | undefined>;
export type ToolSchemas = Map<string, Props>;

export function hasMarkup(text: string | undefined | null): boolean {
  return !!text && MARKERS.some((m) => text.includes(m));
}

function value(raw: string, schema: { type?: string } | undefined): unknown {
  const v = raw.replace(/^\n+|\n+$/g, "");
  if (schema?.type === "string") return v;
  try {
    return JSON.parse(v);
  } catch {
    return v;
  }
}

function parseBlock(body: string, props: ToolSchemas): Array<[string, Record<string, unknown>]> {
  const found: Array<[string, Record<string, unknown>]> = [];
  for (const fm of body.matchAll(FUNC)) {
    const name = fm[1].trim();
    const p = props.get(name) ?? {};
    const args: Record<string, unknown> = {};
    for (const pm of fm[2].matchAll(PARAM)) args[pm[1].trim()] = value(pm[2], p[pm[1].trim()]);
    found.push([name, args]);
  }
  if (!found.length) {
    let obj: unknown;
    try {
      obj = JSON.parse(body);
    } catch {
      obj = undefined;
    }
    const o = obj as { name?: unknown; arguments?: unknown; parameters?: unknown } | undefined;
    if (o && typeof o === "object" && typeof o.name === "string") {
      let args: unknown = o.arguments ?? o.parameters ?? {};
      if (typeof args === "string") {
        try {
          args = JSON.parse(args);
        } catch {
          args = undefined;
        }
      }
      if (args && typeof args === "object" && !Array.isArray(args)) found.push([o.name, args as Record<string, unknown>]);
    }
  }
  return found;
}

export interface Extracted {
  /** The text without any call markup. */
  clean: string;
  /** Complete calls of tools in `tools`. */
  calls: Array<{ name: string; args: Record<string, unknown> }>;
  /** Every call name met (offered or not, complete or not). */
  names: string[];
  /** A call was cut off (unclosed markup). */
  cut: boolean;
}

export function extract(text: string, tools: ToolSchemas): Extracted {
  if (!hasMarkup(text)) return { clean: text, calls: [], names: [], cut: false };
  const calls: Extracted["calls"] = [];
  const names: string[] = [];
  const take = (body: string): string => {
    for (const [name, args] of parseBlock(body, tools)) {
      names.push(name);
      if (tools.has(name)) calls.push({ name, args });
    }
    return "";
  };
  let clean = text.replace(BLOCK, (_m, body: string) => take(body));
  clean = clean.replace(FUNC, (m) => take(m));
  let cut = false;
  const idx = MARKERS.map((m) => clean.indexOf(m)).filter((i) => i >= 0);
  if (idx.length) {
    cut = true;
    const tail = clean.slice(Math.min(...idx));
    const nm = /<function=([^>\s]+)/.exec(tail);
    if (nm) names.push(nm[1]);
    clean = clean.slice(0, Math.min(...idx));
  }
  clean = clean.replace(/<\/?tool_call>/g, "").replace(/\n{3,}/g, "\n\n").trim();
  return { clean, calls, names: [...new Set(names)], cut };
}

type Block = { type: string; text?: string; [k: string]: unknown };

/** Pure: the assistant message with markup turned into calls; `undefined` when there is nothing to do. */
export function fixMessage(content: Block[], tools: ToolSchemas, newId: () => string = () => `call_${randomBytes(6).toString("hex")}`): { content: Block[]; converted: number; dropped: number } | undefined {
  if (!content.some((b) => b.type === "text" && hasMarkup(b.text))) return undefined;
  const hadCalls = content.some((b) => b.type === "toolCall");
  const out: Block[] = [];
  const calls: Block[] = [];
  let dropped = 0;
  let cutNote = false;
  for (const b of content) {
    if (b.type !== "text" || !hasMarkup(b.text)) {
      out.push(b);
      continue;
    }
    const x = extract(b.text ?? "", tools);
    if (x.clean) out.push({ ...b, text: x.clean });
    if (!hadCalls) for (const c of x.calls) calls.push({ type: "toolCall", id: newId(), name: c.name, arguments: c.args });
    dropped += x.names.length - x.calls.length;
    if (x.cut) cutNote = true;
  }
  if (cutNote || (dropped > 0 && !calls.length)) out.push({ type: "text", text: "[a tool call in this reply was incomplete or named an unavailable tool: it was not run]" });
  return { content: [...out, ...calls], converted: calls.length, dropped };
}

export function toolSchemas(pi: ExtensionAPI): ToolSchemas {
  const m: ToolSchemas = new Map();
  try {
    const active = new Set(pi.getActiveTools());
    for (const t of pi.getAllTools() as Array<{ name: string; parameters?: { properties?: Props } }>) {
      if (active.has(t.name)) m.set(t.name, t.parameters?.properties ?? {});
    }
  } catch {
    // no tool list: nothing is converted, the markup is still stripped
  }
  return m;
}

export function installToolfix(pi: ExtensionAPI): void {
  pi.on("message_end", async (e) => {
    const msg = (e as { message?: { role?: string; content?: unknown; stopReason?: string } }).message;
    if (!msg || msg.role !== "assistant" || !Array.isArray(msg.content)) return undefined;
    // a reply cut by the token limit: whatever call it held is incomplete (Pi fails structured ones itself)
    const fixed = fixMessage(msg.content as Block[], msg.stopReason === "length" ? new Map() : toolSchemas(pi));
    if (!fixed) return undefined;
    const stopReason = fixed.converted > 0 ? "toolUse" : msg.stopReason;
    return { message: { ...msg, content: fixed.content, stopReason } as never };
  });
}

registerModule({ name: "toolfix", phase: "guards", order: 40, install: ({ pi }) => installToolfix(pi) });
