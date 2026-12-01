// SPDX-License-Identifier: AGPL-3.0-only
/**
 * A fake OpenAI-compatible endpoint on 127.0.0.1, the shape code-egress
 * exposes: `GET /v1/models` lists the token's models, `POST
 * /v1/chat/completions` streams a fixed answer. No network beyond loopback.
 */
import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";

export interface FakeLlm {
  /** The fake ERI server (brain-assist): `/v1/app/pair` and the models under `/v1/code/llm/v1`. */
  server: string;
  /** A raw OpenAI-compatible endpoint (`/v1`), as code-egress. */
  baseUrl: string;
  /** Paths asked, in order (`GET /v1/budget` …). */
  paths: string[];
  /** Bodies of the chat requests received, parsed. */
  chats: Record<string, unknown>[];
  /** Authorization headers seen, in order. */
  auths: string[];
  close(): Promise<void>;
}

export interface FakeLlmOptions {
  token: string;
  /** The one-time pairing code `/v1/app/pair` exchanges for `token`, once. */
  pairCode?: string;
  /** Ids, or the relay's full entries (`roles`, `paid`, `cost`…). */
  models: (string | { id: string; [k: string]: unknown })[];
  reply: string;
  /** What `GET …/budget` answers (default 404, as a server without the route). */
  budget?: unknown;
  /** Scripts a chat: a tool call instead of the fixed reply. `n` counts the chats received. */
  onChat?: (chat: Record<string, unknown>, n: number) => { tool: string; args: Record<string, unknown> } | string | undefined;
}

function body(req: IncomingMessage): Promise<string> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    req.on("data", (c: Buffer) => chunks.push(c));
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    req.on("error", reject);
  });
}

export async function startFakeLlm(o: FakeLlmOptions): Promise<FakeLlm> {
  const chats: Record<string, unknown>[] = [];
  const auths: string[] = [];
  const paths: string[] = [];
  const ids = o.models.map((m) => (typeof m === "string" ? m : m.id));
  let pairUsed = false;
  const server: Server = createServer(async (req, res) => {
    const json = (status: number, value: unknown) => {
      res.writeHead(status, { "content-type": "application/json" });
      res.end(JSON.stringify(value));
    };
    if (req.method === "POST" && req.url === "/v1/app/pair") {
      const { code } = JSON.parse(await body(req)) as { code?: string };
      if (!o.pairCode || code !== o.pairCode || pairUsed) return json(404, { error: { code: "pairing.invalid" } });
      pairUsed = true;
      return json(200, { token: o.token, name: "eri-cli-alice-test", label: "test" });
    }
    const auth = req.headers.authorization ?? "";
    auths.push(auth);
    if (auth !== `Bearer ${o.token}`) return json(401, { error: { message: "invalid or expired session token" } });
    const path = (req.url ?? "").replace(/^\/v1\/code\/llm/, "");
    paths.push(`${req.method} ${path}`);
    if (req.method === "GET" && path === "/v1/models") {
      return json(200, { object: "list", data: o.models.map((m) => (typeof m === "string" ? { id: m, object: "model" } : { object: "model", ...m })) });
    }
    if (req.method === "GET" && path === "/v1/budget") {
      return o.budget === undefined ? json(404, { error: { message: "not found" } }) : json(200, o.budget);
    }
    if (req.method === "POST" && path === "/v1/chat/completions") {
      const chat = JSON.parse(await body(req)) as Record<string, unknown>;
      chats.push(chat);
      if (!ids.includes(String(chat.model))) return json(403, { error: { message: "model not allowed" } });
      const scripted = o.onChat?.(chat, chats.length);
      res.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
      const base = { id: "chatcmpl-1", object: "chat.completion.chunk", created: 1, model: chat.model };
      const send = (v: unknown) => res.write(`data: ${JSON.stringify(v)}\n\n`);
      send({ ...base, choices: [{ index: 0, delta: { role: "assistant", content: "" }, finish_reason: null }] });
      if (scripted && typeof scripted === "object") {
        const call = { index: 0, id: "call_1", type: "function", function: { name: scripted.tool, arguments: JSON.stringify(scripted.args) } };
        send({ ...base, choices: [{ index: 0, delta: { tool_calls: [call] }, finish_reason: null }] });
        send({ ...base, choices: [{ index: 0, delta: {}, finish_reason: "tool_calls" }] });
      } else {
        for (const word of (scripted ?? o.reply).split(/(?<= )/)) {
          send({ ...base, choices: [{ index: 0, delta: { content: word }, finish_reason: null }] });
        }
        send({ ...base, choices: [{ index: 0, delta: {}, finish_reason: "stop" }] });
      }
      send({ ...base, choices: [], usage: { prompt_tokens: 12, completion_tokens: 5, total_tokens: 17 } });
      res.end("data: [DONE]\n\n");
      return;
    }
    json(404, { error: { message: "not found" } });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  return {
    server: `http://127.0.0.1:${port}`,
    baseUrl: `http://127.0.0.1:${port}/v1`,
    chats,
    auths,
    paths,
    close: () =>
      new Promise<void>((resolve) => {
        server.closeAllConnections();
        server.close(() => resolve());
      }),
  };
}
