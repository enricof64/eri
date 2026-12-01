// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The device's own log of everything the phone or the web did to this session (SPEC §771.1.4): `eri remote log`.
 * One JSON line per command: time, session, what, the decision and the result. It lives in the agent dir (0600), is
 * capped, and its text is masked by the caller (the mirror's redactor) before it gets here.
 */
import { appendFileSync, chmodSync, existsSync, mkdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const FILE = "remote-log.jsonl";
const MAX_BYTES = 256 * 1024;
const KEEP_LINES = 800;

export interface RemoteLogEntry {
  /** Seconds since the epoch. */
  ts: number;
  session: string;
  /** `prompt`, `interrupt`, `mode`, `answer` (from the phone), `question` (asked), `revoked`. */
  cmd: string;
  /** What it was: the text asked (clipped), the mode, the command the question was about. */
  detail?: string;
  /** `allow`, `deny`, `expired`, `terminal-allow`, `terminal-deny`, or the mode. */
  decision?: string;
  /** `accepted`, `refused:<why>`, `done`, `ignored`. */
  result?: string;
}

export function appendRemoteLog(dir: string, e: RemoteLogEntry): void {
  try {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    const file = join(dir, FILE);
    const line = `${JSON.stringify({ ...e, detail: e.detail?.replace(/[\u0000-\u001f\u007f]+/g, " ").slice(0, 300) })}\n`;
    if (!existsSync(file)) writeFileSync(file, "", { mode: 0o600 });
    appendFileSync(file, line);
    if (statSync(file).size > MAX_BYTES) {
      const lines = readFileSync(file, "utf8").split("\n").filter(Boolean);
      const tmp = `${file}.${process.pid}.tmp`;
      writeFileSync(tmp, `${lines.slice(-KEEP_LINES).join("\n")}\n`, { mode: 0o600 });
      chmodSync(tmp, 0o600);
      renameSync(tmp, file);
    }
  } catch {
    // a log that cannot be written must never stop the session
  }
}

export function readRemoteLog(dir: string, limit = 50): RemoteLogEntry[] {
  try {
    const out: RemoteLogEntry[] = [];
    for (const l of readFileSync(join(dir, FILE), "utf8").split("\n").filter(Boolean).slice(-limit)) {
      try {
        const j = JSON.parse(l) as RemoteLogEntry;
        if (typeof j.ts === "number" && typeof j.cmd === "string") out.push(j);
      } catch {
        // skip a damaged line
      }
    }
    return out;
  } catch {
    return [];
  }
}
