// SPDX-License-Identifier: MPL-2.0
/**
 * The «a newer eri exists» line at the start of a terminal session. Reads the
 * same `latest.json` as `eri update` (ERI_UPDATE_URL, else `{server}/app/eri/latest.json`),
 * at most once every 24 h (`<agentDir>/update-check.json`), with a 2 s timeout, off the
 * critical path: the session never waits for it and an unreachable server says nothing.
 * Nothing is printed here: the caller shows the returned text in the TUI only.
 */
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Lang } from "@enricof64/eri-pi/lite";
import { compareVersions, isAllowedUpdateUrl, parseLatest, type Latest } from "./update.ts";

export const UPDATE_CHECK_FILE = "update-check.json";
const DAY = 24 * 3600 * 1000;

interface Cache {
  checkedAt: number;
  url: string;
  latest: Latest;
}

function readCache(dir: string): Cache | null {
  try {
    const c = JSON.parse(readFileSync(join(dir, UPDATE_CHECK_FILE), "utf8")) as Cache;
    const latest = parseLatest(c.latest);
    return typeof c.checkedAt === "number" && typeof c.url === "string" && latest ? { checkedAt: c.checkedAt, url: c.url, latest } : null;
  } catch {
    return null;
  }
}

function writeCache(dir: string, c: Cache): void {
  try {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    const tmp = join(dir, `${UPDATE_CHECK_FILE}.${process.pid}.tmp`);
    writeFileSync(tmp, `${JSON.stringify(c)}\n`, { mode: 0o600 });
    renameSync(tmp, join(dir, UPDATE_CHECK_FILE));
  } catch {
    // a read-only home: we simply check again next time
  }
}

/** True when this run must stay silent: scripts, pipes, child agents, offline, or switched off. */
export function noticeOff(env: NodeJS.ProcessEnv, headless: boolean, piArgs: readonly string[]): boolean {
  if (headless || env.ERI_NO_UPDATE_CHECK === "1" || env.ERI_SUBAGENT_DEPTH || env.CI) return true;
  if (piArgs.includes("--offline") || ["1", "true", "yes"].includes((env.PI_OFFLINE ?? "").toLowerCase())) return true;
  return false;
}

const TEXT = {
  it: "Disponibile eri {v} (hai {cur}): esegui `eri update`.",
  en: "eri {v} is available (you have {cur}): run `eri update`.",
} as const;

export interface NoticeOptions {
  lang: Lang;
  current: string;
  dir: string;
  server?: string;
  env: NodeJS.ProcessEnv;
  fetch?: typeof fetch;
  now?: () => number;
}

/** The line to show, or null (up to date, no source, unreachable). Never throws. */
export async function updateNotice(o: NoticeOptions): Promise<string | null> {
  try {
    const url = o.env.ERI_UPDATE_URL || (o.server ? `${o.server.replace(/\/+$/, "")}/app/eri/latest.json` : "");
    if (!url) return null;
    const now = (o.now ?? Date.now)();
    let latest: Latest | null = null;
    const cached = readCache(o.dir);
    if (cached && cached.url === url && now - cached.checkedAt >= 0 && now - cached.checkedAt < DAY) latest = cached.latest;
    else {
      try {
        const res = await (o.fetch ?? fetch)(url, { signal: AbortSignal.timeout(2000), redirect: "error" });
        latest = res.ok ? parseLatest(await res.json()) : null;
      } catch {
        latest = null;
      }
      // a failed check is remembered too (an unreachable server is asked once a day, not at every start)
      if (latest) writeCache(o.dir, { checkedAt: now, url, latest });
      else if (cached) writeCache(o.dir, { ...cached, checkedAt: now, url });
    }
    if (!latest || compareVersions(latest.version, o.current) <= 0) return null;
    return TEXT[o.lang].replace("{v}", latest.version).replace("{cur}", o.current);
  } catch {
    return null;
  }
}

/**
 * Where this machine looks for `latest.json` when the environment does not say: the profile's `updateUrl`, else the
 * ERI server's `/app/eri/latest.json` (the server, or the one an `eri login` base URL `…/v1/code/llm/v1` belongs to).
 * A raw endpoint with neither gets nothing: no address is built into eri.
 */
export function updateEnv(env: NodeJS.ProcessEnv, cfg: { updateUrl?: string; baseUrl?: string }): NodeJS.ProcessEnv {
  if (env.ERI_UPDATE_URL) return env;
  const fromBase = /^(https?:\/\/.+?)\/v1\/code\/llm\/v1\/?$/.exec(cfg.baseUrl ?? "");
  const derived = fromBase ? `${fromBase[1]}/app/eri/latest.json` : "";
  const url = cfg.updateUrl?.startsWith("https://") ? cfg.updateUrl : derived && isAllowedUpdateUrl(derived) ? derived : "";
  return url ? { ...env, ERI_UPDATE_URL: url } : env;
}
