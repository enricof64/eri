// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri docs sync`: pulls a pack profile from the server's docs-index service into the pack folder (SPEC 781.6).
 * Resumable (HTTP Range into a `.part` file), verified (sha256 of every file against the listing), a no-op when the
 * shard is already current, and it never touches a shard flagged `local_only` (built here, never exchanged).
 */
import { createHash } from "node:crypto";
import { createReadStream, createWriteStream, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, statfsSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Readable, Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import type { Manifest } from "./pack.ts";

const EXTS = ["vec", "scale", "sqlite"] as const;
const SAFE = /^[a-z0-9][a-z0-9-]*$/;

interface FileInfo { name: string; size: number; sha256: string }
interface ListedShard { name: string; manifest: Manifest & { files?: Record<string, { sha256: string; size: number }> }; files: Record<string, FileInfo>; bytes?: number }
export interface Listing { profile: string; shards: ListedShard[]; bytes: number }

export interface SyncOptions {
  dir: string;
  url: string;
  token?: string;
  profile: string;
  fetchFn?: typeof fetch;
  prune?: boolean;
  log?: (line: string) => void;
}
export interface SyncResult { updated: string[]; current: string[]; skipped: string[]; removed: string[]; bytes: number }

export class SyncError extends Error {}

const sha256File = async (path: string): Promise<string> => {
  const h = createHash("sha256");
  for await (const c of createReadStream(path)) h.update(c as Buffer);
  return h.digest("hex");
};

function localManifest(dir: string, name: string): (Manifest & { files?: Record<string, { sha256: string }> }) | null {
  try {
    return JSON.parse(readFileSync(join(dir, `${name}.manifest.json`), "utf8"));
  } catch {
    return null;
  }
}

function isCurrent(dir: string, s: ListedShard): boolean {
  const m = localManifest(dir, s.name);
  if (!m?.files || !existsSync(join(dir, `${s.name}.sqlite`))) return false;
  return EXTS.every((e) => m.files![e]?.sha256 === s.files[e]?.sha256);
}

/** The most one shard file may be (a pack is ~13 GB in all): the listing is the server's word, so its sizes are bounded too. */
const MAX_FILE_BYTES = 64 * 1024 ** 3;
const FILE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;

/** Passes at most `limit` bytes and then fails: a server that streams past the size it listed cannot fill the disk. */
function capped(limit: number, name: string): Transform {
  let n = 0;
  return new Transform({
    transform(chunk: Buffer, _enc, cb) {
      n += chunk.length;
      cb(n > limit ? new SyncError(`${name}: the server sent more than the ${limit} bytes it listed`) : null, chunk);
    },
  });
}

async function download(f: typeof fetch, base: string, token: string | undefined, info: FileInfo, dest: string, log: (l: string) => void): Promise<void> {
  if (!FILE_NAME.test(String(info.name)) || info.name.includes("..")) throw new SyncError(`${String(info.name).slice(0, 60)}: unsafe file name in the listing`);
  if (!Number.isSafeInteger(info.size) || info.size < 0 || info.size > MAX_FILE_BYTES) throw new SyncError(`${info.name}: implausible size in the listing`);
  const part = `${dest}.part`;
  const have = existsSync(part) ? statSync(part).size : 0;
  const headers: Record<string, string> = token ? { authorization: `Bearer ${token}` } : {};
  if (have > 0 && have < info.size) headers.range = `bytes=${have}-`;
  const r = await f(`${base}/v1/file/${encodeURIComponent(info.name)}`, { headers });
  if (r.status !== 200 && r.status !== 206) throw new SyncError(`${info.name}: HTTP ${r.status}`);
  const resume = r.status === 206 && have > 0 && have < info.size;
  if (have > 0 && !resume) log(`${info.name}: the server sent the whole file, starting over`);
  if (!r.body) throw new SyncError(`${info.name}: empty answer`);
  try {
    await pipeline(Readable.fromWeb(r.body as never), capped(resume ? info.size - have : info.size, info.name), createWriteStream(part, { flags: resume ? "a" : "w" }));
  } catch (e) {
    if (e instanceof SyncError) rmSync(part, { force: true });
    throw e;
  }
  if (statSync(part).size !== info.size || (await sha256File(part)) !== info.sha256) {
    rmSync(part, { force: true });
    throw new SyncError(`${info.name}: size or sha256 does not match the listing (the partial file was removed)`);
  }
  renameSync(part, dest);
}

export async function syncPack(o: SyncOptions): Promise<SyncResult> {
  const log = o.log ?? (() => {});
  const f = o.fetchFn ?? fetch;
  const base = o.url.replace(/\/+$/, "");
  mkdirSync(o.dir, { recursive: true });
  let listing: Listing;
  try {
    const r = await f(`${base}/v1/pack?profile=${encodeURIComponent(o.profile)}`, { headers: o.token ? { authorization: `Bearer ${o.token}` } : {} });
    if (r.status === 401) throw new SyncError("the docs server refused the token (ERI_DOCS_TOKEN)");
    if (r.status === 404) throw new SyncError(`unknown profile ${o.profile}`);
    if (!r.ok) throw new SyncError(`the docs server answered HTTP ${r.status}`);
    listing = (await r.json()) as Listing;
    if (!listing || !Array.isArray(listing.shards)) throw new SyncError("the docs server sent an unreadable listing");
  } catch (e) {
    if (e instanceof SyncError) throw e;
    throw new SyncError(`cannot reach the docs server: ${(e as Error).message}`);
  }
  const res: SyncResult = { updated: [], current: [], skipped: [], removed: [], bytes: 0 };
  const todo: ListedShard[] = [];
  for (const s of listing.shards) {
    if (!SAFE.test(s.name) || s.manifest.local_only) { res.skipped.push(s.name); log(`${s.name}: skipped (local only or unsafe name)`); continue; }
    const mine = localManifest(o.dir, s.name);
    if (mine?.local_only) { res.skipped.push(s.name); log(`${s.name}: a local-only shard is here; never replaced`); continue; }
    if (isCurrent(o.dir, s)) { res.current.push(s.name); continue; }
    todo.push(s);
  }
  const need = todo.reduce((n, s) => n + EXTS.reduce((m, e) => m + (s.files[e]?.size ?? 0), 0), 0);
  try {
    const st = statfsSync(o.dir);
    if (need > Number(st.bavail) * Number(st.bsize) * 0.9) throw new SyncError(`not enough free space: ${(need / 1e9).toFixed(1)} GB needed`);
  } catch (e) {
    if (e instanceof SyncError) throw e;       // statfs unavailable: go on
  }
  for (const s of todo) {
    log(`${s.name}: downloading ${(EXTS.reduce((m, e) => m + (s.files[e]?.size ?? 0), 0) / 1e6).toFixed(0)} MB`);
    const staged: [string, string][] = [];
    for (const e of EXTS) {
      const info = s.files[e];
      if (!info) throw new SyncError(`${s.name}: the listing has no .${e} file`);
      const dest = join(o.dir, `${s.name}.${e}.new`);
      await download(f, base, o.token, info, dest, log);
      staged.push([dest, join(o.dir, `${s.name}.${e}`)]);
      res.bytes += info.size;
    }
    // all files verified: put them in place, the manifest last (a shard is "there" when its manifest is)
    for (const [from, to] of staged) renameSync(from, to);
    const tmp = join(o.dir, `${s.name}.manifest.json.new`);
    writeFileSync(tmp, JSON.stringify(s.manifest, null, 1));
    renameSync(tmp, join(o.dir, `${s.name}.manifest.json`));
    res.updated.push(s.name);
  }
  if (o.prune) {
    const wanted = new Set(listing.shards.map((s) => s.name));
    for (const file of readdirSync(o.dir)) {
      const m = /^([a-z0-9][a-z0-9-]*)\.(sqlite|vec|scale|manifest\.json)$/.exec(file);
      if (!m || wanted.has(m[1]) || localManifest(o.dir, m[1])?.local_only) continue;
      rmSync(join(o.dir, file), { force: true });
      if (!res.removed.includes(m[1])) res.removed.push(m[1]);
    }
  }
  return res;
}
