// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The docs pack (SPEC 781.6): the same shards the server builds (SQLite FTS5 + int8 vectors + manifest), searched on the
 * machine with no service. Hybrid search (FTS5 + brute-force dense + RRF) when a query embedder answers, keyword search
 * otherwise; no cross-encoder here. Reads nothing but the pack folder; the only network call is the optional query
 * embedding on the LAN or localhost.
 */
import { closeSync, existsSync, openSync, readFileSync, readSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";
import type { DatabaseSync as Db } from "node:sqlite";
import { zstdDecompressSync } from "node:zlib";
import { copyFlag, type CopyFlag } from "./copy.ts";
import { bestWindow, ftsMatch, queryTerms, truncateKeepCode } from "./text.ts";

// node:sqlite is loaded on first use, not at startup: a machine with no pack never touches it (and Node 22 prints an
// experimental warning when it is loaded)
const openDb = (path: string): Db => {
  const { DatabaseSync } = createRequire(import.meta.url)("node:sqlite") as typeof import("node:sqlite");
  return new DatabaseSync(path, { readOnly: true });
};
export const DIM = 1024;
const RRF_K = 60;
export const EXCERPT_CHARS = 550;
const FAMILIES: Record<string, string[]> = {
  stackoverflow: ["so", "so-hot"], so: ["so", "so-hot"], stackexchange: ["se"], se: ["se"], devdocs: ["devdocs"], man: ["man"],
  mdn: ["mdn"], pep: ["pep"], tldr: ["tldr"], ours: ["ours"], rfc: ["rfc"], xcode: ["swiftui-xcode"], official: ["official"],
};
const SOURCE_LABEL: Record<string, string> = {
  so: "Stack Overflow", "so-hot": "Stack Overflow", se: "Stack Exchange", devdocs: "DevDocs", mdn: "MDN Web Docs", man: "mankier man pages",
  pep: "Python PEP", tldr: "tldr-pages", ours: "Project docs", "swiftui-xcode": "Xcode documentation", official: "Official docs", rfc: "RFC",
};

export interface Manifest {
  source: string;
  units: number;
  dim?: number;
  embedder?: string | null;
  sha256?: string;
  built?: string;
  /** Never synced and never exported: built on this machine from material that may not be redistributed. */
  local_only?: boolean;
}

export interface Hit {
  id: string;
  title: string;
  source: string;
  source_label: string;
  book: string | null;
  kind: string;
  accepted: boolean;
  score: number | null;
  year: number | null;
  licence: string | null;
  author: string | null;
  url: string;
  copy: CopyFlag;
  excerpt: string;
  attribution: string;
}

export interface Unit {
  rowid: number;
  id: string;
  doc: string;
  book: string | null;
  title: string;
  kind: string;
  text: string;
  tags: string;
  score: number;
  accepted: number;
  year: number | null;
  licence: string;
  author: string;
  url_path: string;
  source: string;
  url?: string;
}

export class Shard {
  readonly dir: string;
  readonly source: string;
  readonly manifest: Manifest;
  readonly dim: number;
  private db: Db;
  private fd: number | null = null;
  private scale: Float32Array | null = null;
  private valid: Uint8Array | null = null;

  constructor(dir: string, source: string) {
    this.dir = dir;
    this.source = source;
    this.manifest = JSON.parse(readFileSync(join(dir, `${source}.manifest.json`), "utf8")) as Manifest;
    this.dim = this.manifest.dim ?? DIM;
    this.db = openDb(join(dir, `${source}.sqlite`));
    const vp = join(dir, `${source}.vec`);
    const sp = join(dir, `${source}.scale`);
    if (this.manifest.units && existsSync(vp) && existsSync(sp)) {
      this.fd = openSync(vp, "r");
      const b = readFileSync(sp);
      this.scale = new Float32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));
    }
  }

  get embedder(): string | null {
    return this.manifest.embedder ?? null;
  }
  /** Usable vectors: the file is there AND an embedder produced them (a shard of no embedder is keyword-only). */
  get hasVectors(): boolean {
    return this.fd !== null && !!this.manifest.embedder;
  }
  close(): void {
    if (this.fd !== null) closeSync(this.fd);
    this.fd = null;
    this.db.close();
  }

  private validMask(): Uint8Array {
    if (!this.valid) {
      const rows = this.db.prepare("SELECT has_vec FROM unit ORDER BY rowid").all() as { has_vec: number }[];
      this.valid = Uint8Array.from(rows, (r) => r.has_vec);
    }
    return this.valid;
  }

  ftsTopK(match: string, k = 40): [number, number][] {
    try {
      const rows = this.db.prepare("SELECT rowid AS id, bm25(fts, 3.0, 1.0) AS r FROM fts WHERE fts MATCH ? ORDER BY r LIMIT ?").all(match, k) as { id: number; r: number }[];
      return rows.map((r) => [Number(r.id), -Number(r.r)]);
    } catch {
      return [];
    }
  }

  /** Brute-force cosine over the int8 vectors in 1024-row blocks; rowid = row index + 1. */
  denseTopK(q: Float32Array, k = 40): [number, number][] {
    if (this.fd === null || !this.scale) return [];
    const d = this.dim;
    let norm = 0;
    for (let i = 0; i < d; i++) norm += q[i] * q[i];
    norm = Math.sqrt(norm) || 1;
    const qn = new Float32Array(d);
    for (let i = 0; i < d; i++) qn[i] = q[i] / norm;
    const valid = this.validMask();
    const n = this.manifest.units;
    const block = 1024;
    const buf = Buffer.allocUnsafe(block * d);
    const heap: [number, number][] = [];   // kept small: (row, sim), worst at the end after each sort
    let floor = -Infinity;
    for (let row = 0; row < n; row += block) {
      const m = Math.min(block, n - row);
      readSync(this.fd, buf, 0, m * d, row * d);
      const v = new Int8Array(buf.buffer, buf.byteOffset, m * d);
      for (let r = 0; r < m; r++) {
        if (!valid[row + r]) continue;
        let s = 0;
        const o = r * d;
        for (let i = 0; i < d; i++) s += v[o + i] * qn[i];
        s *= this.scale[row + r];
        if (heap.length < k || s > floor) {
          heap.push([row + r, s]);
          if (heap.length > k * 4) {
            heap.sort((a, b) => b[1] - a[1]);
            heap.length = k;
            floor = heap[k - 1][1];
          }
        }
      }
    }
    heap.sort((a, b) => b[1] - a[1]);
    return heap.slice(0, k).map(([row, s]) => [row + 1, s]);
  }

  get(rowid: number): Unit | null {
    return this.rowToUnit(this.db.prepare("SELECT * FROM unit WHERE rowid = ?").get(rowid));
  }
  getById(id: string): Unit | null {
    return this.rowToUnit(this.db.prepare("SELECT * FROM unit WHERE id = ?").get(id));
  }
  rowidOf(id: string): number | null {
    const r = this.db.prepare("SELECT rowid AS r FROM unit WHERE id = ?").get(id) as { r: number } | undefined;
    return r ? Number(r.r) : null;
  }
  bookKind(rowid: number): { book: string | null; kind: string } | null {
    return (this.db.prepare("SELECT book, kind FROM unit WHERE rowid = ?").get(rowid) as { book: string | null; kind: string } | undefined) ?? null;
  }

  private rowToUnit(r: unknown): Unit | null {
    if (!r) return null;
    const o = r as Record<string, unknown>;
    const text = zstdDecompressSync(o.text_z as Uint8Array).toString("utf8");
    return {
      rowid: Number(o.rowid), id: String(o.id), doc: String(o.doc ?? ""), book: (o.book as string | null) ?? null, title: String(o.title ?? ""),
      kind: String(o.kind ?? "ref"), text, tags: String(o.tags ?? ""), score: Number(o.score ?? 0), accepted: Number(o.accepted ?? 0),
      year: o.year === null || o.year === undefined ? null : Number(o.year), licence: String(o.licence ?? ""), author: String(o.author ?? ""),
      url_path: String(o.url_path ?? ""), source: this.source,
    };
  }
}

function publicUrl(u: Unit): string {
  const p = u.url_path;
  if (p.startsWith("http")) return p;
  switch (u.source) {
    case "so": case "so-hot": return `https://stackoverflow.com/${p}`;
    case "se": return `https://${(u.book ?? "").replace("se-", "")}.stackexchange.com/${p}`;
    case "devdocs": return `https://devdocs.io/${u.book}/${p.split("#")[0]}`;
    case "man": return `https://www.mankier.com/${p}`;
    case "pep": return `https://peps.python.org/${p}`;
    default: return p;
  }
}

export function attribution(u: Unit): string {
  const label = SOURCE_LABEL[u.source] ?? u.source;
  const lic = u.licence || "unknown licence";
  if (u.source === "so" || u.source === "so-hot" || u.source === "se") {
    const site = u.source === "se" ? `Stack Exchange ${(u.book ?? "").replace("se-", "")}` : "Stack Overflow";
    return `${site} post ${u.id.split(":").pop()} by ${u.author || "unknown"}, ${lic} (${u.url})`;
  }
  return `${label} ${u.book ?? ""}: ${u.title}, ${lic} (${u.url})`.replace("  ", " ");
}

function toHit(u: Unit, terms: string[]): Hit {
  u.url = publicUrl(u);
  let text = u.text;
  if (u.kind === "qa" && text.includes("\nA")) text = text.slice(text.indexOf("\nA") + 1);
  return {
    id: u.id, title: u.title, source: u.source, source_label: SOURCE_LABEL[u.source] ?? u.source, book: u.book, kind: u.kind,
    accepted: !!u.accepted, score: u.score, year: u.year, licence: u.licence, author: u.author, url: u.url, copy: copyFlag(u.licence),
    excerpt: bestWindow(text, terms, EXCERPT_CHARS), attribution: attribution(u),
  };
}

export interface SearchOpts {
  source?: string;
  lang?: string;
  kind?: string;
  limit?: number;
}
export interface SearchResult {
  /** `hybrid` or `keyword`: said in the header so the model and the person know which one answered. */
  mode: "hybrid" | "keyword";
  results: Hit[];
  note?: string;
}
export interface OpenResult {
  id: string; title: string; source: string; source_label: string; kind: string; licence: string; author: string; url: string;
  copy: CopyFlag; accepted: boolean; score: number; year: number | null; text: string; attribution: string;
}

/** The query embedder: a vector, or null/throw when none answers (then the search is keyword-only). */
export type QueryEmbedder = (text: string) => Promise<Float32Array | null>;

export class DocsPack {
  readonly shards = new Map<string, Shard>();
  readonly denseOff = new Map<string, string>();
  readonly dir: string;
  private embed: QueryEmbedder | null;
  private embedName: string | null;

  constructor(dir: string, embed: QueryEmbedder | null = null, embedName: string | null = null) {
    this.dir = dir;
    this.embed = embed;
    this.embedName = embedName;
    this.reload();
  }

  static exists(dir: string): boolean {
    try {
      return existsSync(dir) && readdirSync(dir).some((f) => f.endsWith(".manifest.json"));
    } catch {
      return false;
    }
  }

  reload(): void {
    for (const s of this.shards.values()) s.close();
    this.shards.clear();
    this.denseOff.clear();
    for (const f of readdirSync(this.dir).sort()) {
      if (!f.endsWith(".manifest.json") || f === "manifest.json") continue;
      const name = f.slice(0, -".manifest.json".length);
      if (!existsSync(join(this.dir, `${name}.sqlite`))) continue;
      try {
        const sh = new Shard(this.dir, name);
        this.shards.set(name, sh);
        if (sh.embedder && this.embedName && sh.embedder !== this.embedName) this.denseOff.set(name, `embedder mismatch ${sh.embedder} != ${this.embedName}`);
      } catch {
        /* one unreadable shard must not take the rest down */
      }
    }
    // the hot tier is a subset of the full shard: when both are present, search only the full one
    if (this.shards.has("so") && this.shards.has("so-hot")) {
      this.shards.get("so-hot")!.close();
      this.shards.delete("so-hot");
    }
  }

  close(): void {
    for (const s of this.shards.values()) s.close();
    this.shards.clear();
  }

  private eligible(source?: string): { names: string[]; book?: string } {
    if (!source) return { names: [...this.shards.keys()] };
    const s = source.toLowerCase();
    if (FAMILIES[s]) return { names: FAMILIES[s].filter((n) => this.shards.has(n)) };
    return { names: [...this.shards.keys()], book: s };
  }

  async search(query: string, o: SearchOpts = {}): Promise<SearchResult> {
    const limit = Math.max(1, Math.min(4, Math.trunc(o.limit ?? 3)));
    const terms = queryTerms(query);
    const { names, book } = this.eligible(o.source);
    const match = ftsMatch(terms);
    let qvec: Float32Array | null = null;
    let mode: "hybrid" | "keyword" = "keyword";
    if (this.embed && names.some((n) => !this.denseOff.has(n) && this.shards.get(n)!.hasVectors)) {
      try {
        qvec = await this.embed(query);
        if (qvec) mode = "hybrid";
      } catch {
        qvec = null;
      }
    }
    const filtered = !!(book || o.kind);
    const ranked = new Map<string, number>();
    for (const n of names) {
      const sh = this.shards.get(n)!;
      const legs: [number, number][][] = [];
      if (match) legs.push(sh.ftsTopK(match, filtered ? 120 : 40));
      if (qvec && !this.denseOff.has(n)) legs.push(sh.denseTopK(qvec, filtered ? 120 : 40));
      for (const leg of legs) {
        let rank = 0;
        for (const [rid] of leg) {
          if (filtered) {
            const bk = sh.bookKind(rid);
            if (!bk || (book && bk.book !== book && !(bk.book ?? "").endsWith(book)) || (o.kind && bk.kind !== o.kind)) continue;
          }
          rank++;
          const key = `${n}\u0000${rid}`;
          ranked.set(key, (ranked.get(key) ?? 0) + 1 / (RRF_K + rank));
          if (rank >= 40) break;
        }
      }
    }
    const nowYear = new Date().getUTCFullYear();
    const cands: [number, Unit][] = [];
    for (const [key, s] of ranked) {
      const [n, rid] = key.split("\u0000");
      const u = this.shards.get(n)!.get(Number(rid));
      if (!u) continue;
      let boost = 1;
      if (o.lang) {
        const tags = u.tags.split(/\s+/);
        if ((u.book ?? "").includes(o.lang) || tags.includes(o.lang) || tags.some((t) => t === o.lang || t.startsWith(`${o.lang}-`))) boost *= 1.25;
      }
      boost *= 1 + 0.15 * (u.accepted ? 1 : 0) + 0.04 * Math.log10(1 + Math.max(u.score, 0));
      if (u.year && nowYear - u.year > 8) boost *= 0.93;
      cands.push([s * boost, u]);
    }
    cands.sort((a, b) => b[0] - a[0]);
    return { mode, results: cands.slice(0, limit).map(([, u]) => toHit(u, terms)) };
  }

  open(id: string, part?: string, maxChars = 2000): OpenResult | null {
    const cap = Math.max(500, Math.min(4000, Math.trunc(maxChars)));
    for (const sh of this.shards.values()) {
      const rid = sh.rowidOf(id);
      if (rid === null) continue;
      let u = sh.get(rid)!;
      if ((part === "next" || part === "prev") && u.kind !== "qa") {
        const nb = sh.get(rid + (part === "next" ? 1 : -1));
        if (nb && nb.doc === u.doc) u = nb;
      }
      let text = u.text;
      if (u.kind === "qa" && part) {
        if (part === "q") text = text.split("\nA", 1)[0];
        else if (part === "a2" || part === "next") {
          const m = /\nA2 \([\s\S]*/.exec(text);
          if (m) text = text.slice(m.index + 1);
        }
      }
      u.url = publicUrl(u);
      return {
        id: u.id, title: u.title, source: u.source, source_label: SOURCE_LABEL[u.source] ?? u.source, kind: u.kind, licence: u.licence,
        author: u.author, url: u.url, copy: copyFlag(u.licence), accepted: !!u.accepted, score: u.score, year: u.year,
        text: truncateKeepCode(text, cap), attribution: attribution(u),
      };
    }
    return null;
  }

  stats(): { shards: Record<string, { units: number; embedder: string | null; dense: boolean; local_only: boolean }> } {
    const shards: Record<string, { units: number; embedder: string | null; dense: boolean; local_only: boolean }> = {};
    for (const [n, s] of this.shards) shards[n] = { units: s.manifest.units, embedder: s.embedder, dense: s.hasVectors && !this.denseOff.has(n), local_only: !!s.manifest.local_only };
    return { shards };
  }
}

/** A query embedder over an OpenAI-compatible `/embeddings` endpoint (a local `llama-server --embedding`, or the server's). */
export function httpEmbedder(baseUrl: string, model: string, key = "none", timeoutMs = 4000): QueryEmbedder {
  const url = `${baseUrl.replace(/\/+$/, "")}/embeddings`;
  return async (text) => {
    const r = await fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${key}` },
      body: JSON.stringify({ model, input: [text.slice(0, 2000)] }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!r.ok) return null;
    const j = (await r.json()) as { data?: { embedding?: number[] }[] };
    const e = j.data?.[0]?.embedding;
    return e && e.length === DIM ? Float32Array.from(e) : null;
  };
}
