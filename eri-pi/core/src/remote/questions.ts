// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Approval questions relayed to the phone (SPEC §771 phase 1). When the terminal would ask «may I run this?», the same
 * question is posted to the person's own server; the person may answer from ERI Chat/the web, or at the terminal, and the
 * FIRST answer wins. The server keeps the request open for 45 s (`expires_in`): no answer from the phone = a No, and a
 * question that nobody answered on the phone is never queued for later.
 *
 * The server only carries a word («allow» / «deny») for a request THIS machine opened; the command that runs is the one
 * this machine asked about, never one the server names.
 */
export type RemoteDecision = "allow" | "deny" | "expired" | "none";

export interface RemoteAnswer {
  decision: RemoteDecision;
  /** «Yes for this session»: the phone ticked «remember». */
  remember: boolean;
  from: "phone" | "timeout" | "none";
}

export interface QuestionInfo {
  kind: "command" | "write" | "edit" | "web" | "tool";
  command: string;
  cwd: string;
}

export interface QuestionTransport {
  /** Posts the question; null when the server did not take it (offline, off, too many). */
  open(info: QuestionInfo): Promise<{ id: string; expiresInS: number } | null>;
  /** Tells the server the question is closed here (the terminal answered, or the time ran out). */
  resolve(id: string, decision: "allow" | "deny" | "expired"): Promise<void>;
}

export interface RemoteQuestion {
  /** Resolves ONCE: the phone's answer, the 45 s timeout, or `none` when the server never took the question. */
  result: Promise<RemoteAnswer>;
  /** The terminal answered first: close the card on the phone. */
  close(local: "allow" | "deny"): void;
}

export const QUESTION_TTL_S = 45;

export class RemoteQuestions {
  private pending = new Map<string, (a: RemoteAnswer) => void>();
  private t: QuestionTransport;
  /** Called when a question opens or closes (the poll then reports `waiting`/`running` at once). */
  onChange?: () => void;
  private ttlMs: (s: number) => number;
  constructor(t: QuestionTransport, o: { onChange?: () => void; ttlMs?: (serverS: number) => number } = {}) {
    this.t = t;
    this.onChange = o.onChange;
    this.ttlMs = o.ttlMs ?? ((s) => Math.max(5, Math.min(120, s)) * 1000);
  }

  /** At least one question is open and could still be answered from the phone. */
  waiting(): boolean {
    return this.pending.size > 0;
  }

  open(info: QuestionInfo): RemoteQuestion {
    let done: (a: RemoteAnswer) => void = () => undefined;
    let settled = false;
    let id: string | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const result = new Promise<RemoteAnswer>((res) => {
      done = (a) => {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        if (id) this.pending.delete(id);
        res(a);
        this.onChange?.();
      };
    });
    // a placeholder key until the server gives the id, so `waiting()` is true while the card is being posted
    const placeholder = `pending:${Math.random()}`;
    this.pending.set(placeholder, done);
    void this.t
      .open(info)
      .then((r) => {
        this.pending.delete(placeholder);
        if (settled) {
          // the terminal answered before the server even took it: close the card right away
          if (r) void this.t.resolve(r.id, "deny").catch(() => undefined);
          return;
        }
        if (!r) return done({ decision: "none", remember: false, from: "none" });
        id = r.id;
        this.pending.set(id, done);
        this.onChange?.();
        timer = setTimeout(() => {
          if (settled) return;
          void this.t.resolve(r.id, "expired").catch(() => undefined);
          done({ decision: "expired", remember: false, from: "timeout" });
        }, this.ttlMs(r.expiresInS));
        timer.unref?.();
      })
      .catch(() => done({ decision: "none", remember: false, from: "none" }));
    return {
      result,
      close: (local) => {
        if (settled) return;
        const was = id;
        done({ decision: local, remember: false, from: "none" });
        if (was) void this.t.resolve(was, local).catch(() => undefined);
      },
    };
  }

  /** A phone's answer came back with a poll. False = not a question we have open (late, repeated, invented). */
  answer(requestId: string, decision: "allow" | "deny", remember: boolean): boolean {
    const done = this.pending.get(requestId);
    if (!done || requestId.startsWith("pending:")) return false;
    done({ decision, remember: remember && decision === "allow", from: "phone" });
    return true;
  }

  /** Turn ended, interrupted, revoked or the session closed: every open question becomes a No. */
  cancelAll(): void {
    for (const [id, done] of [...this.pending]) {
      done({ decision: "deny", remember: false, from: "none" });
      if (!id.startsWith("pending:")) void this.t.resolve(id, "deny").catch(() => undefined);
    }
  }
}
