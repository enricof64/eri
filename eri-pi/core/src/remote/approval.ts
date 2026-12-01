// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Remote control, phase 2 (SPEC §677; design `docs/design/2026-11-25-eri-cli-remote-control.md` §2): a command in a
 * remote turn runs only after a SIGNED approval from the phone, never on the server's word.
 *
 * Off by default, at two levels: `ERI_REMOTE_APPROVALS=1` in the environment AND a phone key pinned on THIS machine
 * (`eri remote pair`, typed confirmation of the fingerprint at the terminal). With either missing, a remote turn stays
 * read-only exactly as in phase 1.
 *
 * The frame the phone signs (Ed25519 over a fixed text, not over JSON, so there is nothing to canonicalise):
 *   eri-approval-v1 \n session \n qid \n cmdHash \n decision \n nonce \n counter \n exp
 *  - `qid`: the question this machine asked, random, answered at most once;
 *  - `cmdHash`: sha256 of the tool and ALL its arguments as THIS machine saw them: a different command text is a
 *    different hash, so an approval cannot be moved from one command to another;
 *  - `exp`: seconds since the epoch, at most MAX_TTL_S ahead; `counter`: strictly increasing per pinned key, kept on disk.
 * What the server may do with these: carry them, delay them, drop them. It cannot make one.
 */
import { createHash, createPublicKey, randomBytes, verify } from "node:crypto";
import { chmodSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";

export const REMOTE_APPROVALS_ENV = "ERI_REMOTE_APPROVALS";
export const MAX_TTL_S = 120;
export const QUESTION_TIMEOUT_S = 120;
const KEY_FILE = "remote-key.json";
// the fixed prefix of a raw Ed25519 public key in SPKI DER
const SPKI_ED25519 = Buffer.from("302a300506032b6570032100", "hex");

export const remoteApprovalsOn = (env: NodeJS.ProcessEnv): boolean => env[REMOTE_APPROVALS_ENV] === "1";

export interface PinnedKey {
  /** Raw 32-byte Ed25519 public key, base64. */
  publicKey: string;
  fingerprint: string;
  pinnedAt: number;
  /** The highest counter accepted from this key. */
  counter: number;
}

/** Four-character groups of the first 128 bits of sha256(public key): what both screens show, to compare by eye. */
export function fingerprintOf(publicKeyB64: string): string {
  const h = createHash("sha256").update(Buffer.from(publicKeyB64, "base64")).digest("hex").slice(0, 32);
  return h.match(/.{4}/g)!.join(" ");
}

export function validPublicKey(b64: string): boolean {
  try {
    const raw = Buffer.from(b64, "base64");
    if (raw.length !== 32 || raw.toString("base64") !== b64) return false;
    createPublicKey({ key: Buffer.concat([SPKI_ED25519, raw]), format: "der", type: "spki" });
    return true;
  } catch {
    return false;
  }
}

export function readPinned(dir: string): PinnedKey | null {
  try {
    const j = JSON.parse(readFileSync(join(dir, KEY_FILE), "utf8")) as Partial<PinnedKey>;
    if (typeof j.publicKey !== "string" || !validPublicKey(j.publicKey)) return null;
    return { publicKey: j.publicKey, fingerprint: fingerprintOf(j.publicKey), pinnedAt: Number(j.pinnedAt) || 0, counter: Number.isSafeInteger(j.counter) ? Number(j.counter) : 0 };
  } catch {
    return null;
  }
}

function writePinned(dir: string, k: PinnedKey | null): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const file = join(dir, KEY_FILE);
  if (!k) {
    writeFileSync(file, "{}\n", { mode: 0o600 });
    return;
  }
  const tmp = `${file}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify({ publicKey: k.publicKey, pinnedAt: k.pinnedAt, counter: k.counter }, null, 2)}\n`, { mode: 0o600 });
  chmodSync(tmp, 0o600);
  renameSync(tmp, file);
}

/** Pins a key (the person already compared the fingerprint). A new key resets the counter. */
export function pinKey(dir: string, publicKeyB64: string, now = Date.now()): PinnedKey | null {
  if (!validPublicKey(publicKeyB64)) return null;
  const k: PinnedKey = { publicKey: publicKeyB64, fingerprint: fingerprintOf(publicKeyB64), pinnedAt: now, counter: 0 };
  writePinned(dir, k);
  return k;
}

export const unpinKey = (dir: string): void => writePinned(dir, null);

function stableJson(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(stableJson).join(",")}]`;
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return `{${Object.keys(o).sort().map((k) => `${JSON.stringify(k)}:${stableJson(o[k])}`).join(",")}}`;
  }
  return JSON.stringify(v) ?? "null";
}

/** What the phone's approval is bound to: the tool and every argument. */
export function commandHash(tool: string, input: Record<string, unknown>): string {
  return createHash("sha256").update(`${tool}\0${stableJson(input)}`).digest("hex");
}

export interface ApprovalFrame {
  session: string;
  qid: string;
  cmdHash: string;
  decision: "approve" | "deny";
  nonce: string;
  counter: number;
  exp: number;
  /** Base64 Ed25519 signature of `frameText(frame)`. */
  sig: string;
}

export const frameText = (f: Omit<ApprovalFrame, "sig">): string => ["eri-approval-v1", f.session, f.qid, f.cmdHash, f.decision, f.nonce, f.counter, f.exp].join("\n");

/** A frame from the wire, or null: every field present and of the right type, sizes bounded. */
export function parseFrame(x: unknown): ApprovalFrame | null {
  if (!x || typeof x !== "object") return null;
  const f = x as Record<string, unknown>;
  const str = (k: string, re: RegExp) => (typeof f[k] === "string" && re.test(f[k] as string) ? (f[k] as string) : null);
  const session = str("session", /^[\w.:-]{1,80}$/);
  const qid = str("qid", /^q_[0-9a-f]{24}$/);
  const cmdHash = str("cmdHash", /^[0-9a-f]{64}$/);
  const nonce = str("nonce", /^[\w+/=-]{8,64}$/);
  const sig = str("sig", /^[A-Za-z0-9+/]{86}==$/);
  if (!session || !qid || !cmdHash || !nonce || !sig) return null;
  if (f.decision !== "approve" && f.decision !== "deny") return null;
  if (!Number.isSafeInteger(f.counter) || !Number.isSafeInteger(f.exp)) return null;
  return { session, qid, cmdHash, decision: f.decision, nonce, counter: f.counter as number, exp: f.exp as number, sig };
}

export interface Question {
  qid: string;
  session: string;
  tool: string;
  /** The whole command or call, for the card on the phone: never clipped. */
  summary: string;
  reason: string;
  cmdHash: string;
  expires: number;
}

export interface BrokerOptions {
  dir: string;
  session: () => string;
  /** Sends the question towards the phone (the transport); errors are the transport's own. */
  publish: (q: Question) => void | Promise<void>;
  now?: () => number;
  timeoutS?: number;
}

export type Verdict = { ok: true; decision: "approve" | "deny" } | { ok: false; reason: string };

export class RemoteApprovals {
  private pending = new Map<string, { q: Question; done: (approved: boolean) => void }>();
  private seen = new Set<string>();
  private o: BrokerOptions;
  constructor(o: BrokerOptions) {
    this.o = o;
  }
  private now(): number {
    return (this.o.now ?? Date.now)();
  }

  /** Asks the phone. Resolves true ONLY for a valid signed approval of exactly this call; everything else is false. */
  ask(tool: string, input: Record<string, unknown>, summary: string, reason: string, signal?: AbortSignal): Promise<boolean> {
    if (!readPinned(this.o.dir)) return Promise.resolve(false);
    const qid = `q_${randomBytes(12).toString("hex")}`;
    const ms = (this.o.timeoutS ?? QUESTION_TIMEOUT_S) * 1000;
    const q: Question = { qid, session: this.o.session(), tool, summary, reason, cmdHash: commandHash(tool, input), expires: Math.floor((this.now() + ms) / 1000) };
    return new Promise<boolean>((resolve) => {
      const timer = setTimeout(() => finish(false), ms);
      const finish = (v: boolean) => {
        clearTimeout(timer);
        this.pending.delete(qid);
        signal?.removeEventListener("abort", onAbort);
        resolve(v);
      };
      const onAbort = () => finish(false);
      signal?.addEventListener("abort", onAbort, { once: true });
      this.pending.set(qid, { q, done: finish });
      // a transport that fails just leaves the question to time out: a No
      Promise.resolve()
        .then(() => this.o.publish(q))
        .catch(() => {});
    });
  }

  /** A frame from the wire. Resolves the question only when every check passes. */
  submit(raw: unknown): Verdict {
    const f = parseFrame(raw);
    if (!f) return { ok: false, reason: "malformed" };
    const p = this.pending.get(f.qid);
    if (!p) return { ok: false, reason: "no such question (answered, expired or never asked)" };
    const key = readPinned(this.o.dir);
    if (!key) return { ok: false, reason: "no key pinned" };
    if (f.session !== p.q.session || f.session !== this.o.session()) return { ok: false, reason: "another session" };
    if (f.cmdHash !== p.q.cmdHash) return { ok: false, reason: "not the command that was asked" };
    const nowS = Math.floor(this.now() / 1000);
    if (f.exp < nowS) return { ok: false, reason: "expired" };
    if (f.exp > nowS + MAX_TTL_S) return { ok: false, reason: "expiry too far ahead" };
    if (f.counter <= key.counter) return { ok: false, reason: "replayed (counter)" };
    if (this.seen.has(f.nonce)) return { ok: false, reason: "replayed (nonce)" };
    let good = false;
    try {
      const pub = createPublicKey({ key: Buffer.concat([SPKI_ED25519, Buffer.from(key.publicKey, "base64")]), format: "der", type: "spki" });
      good = verify(null, Buffer.from(frameText(f)), pub, Buffer.from(f.sig, "base64"));
    } catch {
      good = false;
    }
    if (!good) return { ok: false, reason: "bad signature" };
    // the question is used up whatever the answer is; the counter only moves forward
    this.seen.add(f.nonce);
    if (this.seen.size > 500) this.seen.delete(this.seen.values().next().value as string);
    writePinned(this.o.dir, { ...key, counter: f.counter });
    p.done(f.decision === "approve");
    return { ok: true, decision: f.decision };
  }

  /** Questions waiting for the phone (for a status line, or a transport that asks again). */
  waiting(): Question[] {
    return [...this.pending.values()].map((p) => p.q);
  }

  /** The session ended or remote control was turned off: every open question is a No. */
  cancelAll(): void {
    for (const p of [...this.pending.values()]) p.done(false);
  }
}
