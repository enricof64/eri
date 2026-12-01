// SPDX-License-Identifier: AGPL-3.0-only
/**
 * What a person can paste into `eri login`: the «Collega l'app» QR of the
 * dashboard (SPEC §4.A-bis) in any of its shapes, or a bare credential.
 *
 *   {"v":2,"server":"https://…","pair":"sbpair_…","name":"…"}   QR JSON
 *   brain://add-profile?server=…&pair=…&name=…                  QR URI
 *   sbpair_…                                                    the one-time code alone
 *   sbmcp_… (or any token68)                                    a device token
 * The old QR shapes with `token` instead of `pair` are read too.
 */
export interface Invite {
  server?: string;
  /** One-time pairing code (5 minutes, single use), exchanged with `POST /v1/app/pair`. */
  code?: string;
  /** A device token, used as is. */
  token?: string;
}

const PAIR_RE = /^sbpair_[A-Za-z0-9_-]{16,128}$/;

function fromFields(server: unknown, pair: unknown, token: unknown): Invite {
  const out: Invite = {};
  if (typeof server === "string" && server.trim()) out.server = server.trim();
  if (typeof pair === "string" && PAIR_RE.test(pair.trim())) out.code = pair.trim();
  else if (typeof token === "string" && token.trim()) out.token = token.trim();
  return out;
}

export function parseInvite(text: string): Invite {
  const s = text.trim();
  if (!s) return {};
  if (s.startsWith("{")) {
    try {
      const j = JSON.parse(s) as Record<string, unknown>;
      return fromFields(j.server, j.pair, j.token);
    } catch {
      return {};
    }
  }
  if (/^brain:\/\//i.test(s)) {
    try {
      const u = new URL(s);
      return fromFields(u.searchParams.get("server"), u.searchParams.get("pair"), u.searchParams.get("token"));
    } catch {
      return {};
    }
  }
  if (PAIR_RE.test(s)) return { code: s };
  return { token: s };
}

/** The OpenAI-compatible base of a server's local ERI Code models (SPEC §93.5). */
export function llmBase(server: string): string {
  return `${server.replace(/\/+$/, "")}/v1/code/llm/v1`;
}
