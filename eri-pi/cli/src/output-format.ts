// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri -p "prompt" --output-format text|json|stream-json` (SPEC §791), the headless contract scripts and CI expect from
 * Claude Code:
 *
 *   text         the answer, as now (default)
 *   stream-json  one JSON event per line as the run goes (Pi's `--mode json` events)
 *   json         ONE JSON object at the end: {type:"result", subtype, is_error, result, num_turns, duration_ms, usage}
 *
 * `json` runs Pi in its JSON event mode and folds the events into that object, so a script reads one document. The
 * folding is pure (`ResultCollector`); capturing what Pi writes to stdout is `captureStdout`. `--input-format` is not done.
 */
import { registerGlobalFlag } from "./registry.ts";

export const OUTPUT_FORMATS = ["text", "json", "stream-json"] as const;
export type OutputFormat = (typeof OUTPUT_FORMATS)[number];

registerGlobalFlag({
  name: "--output-format",
  values: OUTPUT_FORMATS,
  set: (out, v) => {
    out.outputFormat = v as OutputFormat;
    return null;
  },
});

/** The Pi arguments for a format: `--mode json` for the two JSON ones, unless the person chose a mode. */
export function applyOutputFormat(piArgs: readonly string[], format: OutputFormat | undefined): string[] {
  if (!format || format === "text") return [...piArgs];
  const hasMode = piArgs.some((a) => a === "--mode" || a.startsWith("--mode="));
  const hasPrint = piArgs.includes("-p") || piArgs.includes("--print");
  return [...(hasPrint ? [] : ["-p"]), ...(hasMode ? [] : ["--mode", "json"]), ...piArgs];
}

export interface ResultObject {
  type: "result";
  subtype: "success" | "error";
  is_error: boolean;
  result: string;
  num_turns: number;
  duration_ms: number;
  usage: { input_tokens: number; output_tokens: number; cost_usd: number };
}

/** Folds Pi's JSON event lines into the final result object. */
export class ResultCollector {
  private buf = "";
  private text = "";
  private turns = 0;
  private failed = false;
  private input = 0;
  private output = 0;
  private cost = 0;
  private readonly started = Date.now();

  push(chunk: string): void {
    this.buf += chunk;
    const lines = this.buf.split("\n");
    this.buf = lines.pop() ?? "";
    lines.forEach((l) => this.line(l));
  }

  private line(l: string): void {
    let ev: { type?: string; message?: { role?: string; content?: Array<{ type?: string; text?: string }>; stopReason?: string; usage?: { input?: number; output?: number; cost?: { total?: number } } } };
    try {
      ev = JSON.parse(l);
    } catch {
      return;
    }
    const m = ev.message;
    if (ev.type !== "message_end" || m?.role !== "assistant") return;
    this.turns++;
    const t = (m.content ?? []).filter((c) => c.type === "text").map((c) => c.text ?? "").join("\n");
    if (t.trim()) this.text = t;
    this.failed = m.stopReason === "error" || m.stopReason === "aborted";
    this.input += Number(m.usage?.input) || 0;
    this.output += Number(m.usage?.output) || 0;
    this.cost += Number(m.usage?.cost?.total) || 0;
  }

  result(exitCode: number): ResultObject {
    if (this.buf.trim()) this.line(this.buf);
    this.buf = "";
    const is_error = this.failed || exitCode !== 0;
    return {
      type: "result",
      subtype: is_error ? "error" : "success",
      is_error,
      result: this.text,
      num_turns: this.turns,
      duration_ms: Date.now() - this.started,
      usage: { input_tokens: this.input, output_tokens: this.output, cost_usd: Math.round(this.cost * 1e6) / 1e6 },
    };
  }
}

/** Runs `fn` with everything written to `stream` handed to `onChunk` instead (restored afterwards, also on a throw). */
export async function captureStdout<T>(stream: NodeJS.WriteStream, onChunk: (s: string) => void, fn: () => Promise<T>): Promise<T> {
  const original = stream.write;
  (stream as { write: unknown }).write = (chunk: unknown, ...rest: unknown[]): boolean => {
    onChunk(typeof chunk === "string" ? chunk : Buffer.from(chunk as Uint8Array).toString("utf8"));
    const cb = rest.find((r) => typeof r === "function") as (() => void) | undefined;
    cb?.();
    return true;
  };
  try {
    return await fn();
  } finally {
    (stream as { write: unknown }).write = original;
  }
}
