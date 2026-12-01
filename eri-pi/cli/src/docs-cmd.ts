// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri docs sync [--pack lite|full] [--url URL] [--prune]` and `eri docs status` (SPEC 781.6): the offline docs pack on
 * this machine. The pack is a folder of shards (ERI_DOCS_DIR, default ~/.eri/docs); `docs_search` / `docs_open` work from it
 * with the server unreachable. `sync` needs the docs server (ERI_DOCS_URL or --url) and its token (ERI_DOCS_TOKEN, never an
 * argument); a shard built on this machine and flagged local-only is never uploaded, replaced or removed.
 * (`--profile` is eri's global server-profile flag, so the pack is chosen with `--pack`.)
 */
import { registerCommand } from "./registry.ts";
import { DocsPack, SyncError, docsDir, syncPack, type Lang } from "@enricof64/eri-pi";
import { EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";

export interface DocsArgs {
  sub?: string;
  pack?: string;
  url?: string;
  prune?: boolean;
}

const USAGE = "usage: eri docs sync [--pack lite|full] [--url URL] [--prune] | status";
const HELP = `${USAGE}
  The offline docs pack of this machine (Stack Overflow good answers, DevDocs, MDN, man pages, PEPs, tldr, our tools' docs):
  \`sync\` downloads or updates it from the docs server (ERI_DOCS_URL, token in ERI_DOCS_TOKEN), resumable and verified, and does
  nothing when it is current. \`status\` shows what is here. lite is about 3-4 GB, full about 13 GB. Folder: ERI_DOCS_DIR (default ~/.eri/docs).
  The docs_search / docs_open tools appear in a session when the pack exists; keyword search always works, vector search needs
  ERI_DOCS_EMBED_URL (a local embedding server).`;

const EXIT_FAIL = 3;                       // not a usage error: the server or the download failed
const mb = (n: number): string => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${(n / 1e6).toFixed(0)} MB`);

export async function docsCommand(a: DocsArgs, _lang: Lang, io: Io): Promise<number> {
  const out = (x: string) => io.stdout.write(`${x}\n`);
  const dir = docsDir(io.env);
  if (a.sub === "status" || (a.sub === undefined)) {
    if (!DocsPack.exists(dir)) {
      out(`No docs pack in ${dir}. Run: eri docs sync`);
      return EXIT_OK;
    }
    const p = new DocsPack(dir);
    const st = p.stats().shards;
    out(`Docs pack: ${dir}`);
    for (const [n, s] of Object.entries(st)) out(`  ${n.padEnd(14)} ${String(s.units).padStart(9)} units  ${s.local_only ? "local only" : s.embedder ?? "keyword only"}`);
    out(io.env.ERI_DOCS_EMBED_URL ? `Vector search: ${io.env.ERI_DOCS_EMBED_URL}` : "Vector search: off (set ERI_DOCS_EMBED_URL to a local embedding server); keyword search works");
    p.close();
    return EXIT_OK;
  }
  if (a.sub !== "sync") {
    io.stderr.write(`eri: ${USAGE}\n`);
    return EXIT_USAGE;
  }
  const url = a.url ?? io.env.ERI_DOCS_URL;
  if (!url || !/^https?:\/\//.test(url)) {
    io.stderr.write("eri: no docs server: set ERI_DOCS_URL or pass --url http(s)://...\n");
    return EXIT_USAGE;
  }
  const pack = a.pack ?? "lite";
  try {
    const r = await syncPack({ dir, url, token: io.env.ERI_DOCS_TOKEN, profile: pack, fetchFn: io.fetch, prune: a.prune, log: (l) => out(l) });
    out(`Docs pack "${pack}": ${r.updated.length} updated (${mb(r.bytes)}), ${r.current.length} already current${r.skipped.length ? `, ${r.skipped.length} skipped` : ""}${r.removed.length ? `, ${r.removed.length} removed` : ""}.`);
    return EXIT_OK;
  } catch (e) {
    io.stderr.write(`eri: ${e instanceof SyncError ? e.message : (e as Error).message}\n`);
    return EXIT_FAIL;
  }
}

registerCommand({
  name: "docs",
  order: 15,
  desc: "the offline docs pack (search without a server)",
  subs: ["sync", "status"],
  flags: [{ name: "--pack", value: ["lite", "full"] }, { name: "--url", value: true }, { name: "--prune" }],
  help: { it: HELP, en: HELP },       // English only on GitHub (the Italian copy of other commands predates that rule)
  parse: ({ argv, i, out, valueOf }) => {
    const a = argv[i];
    const d = (out.docsArgs ??= {});
    const pack = valueOf("--pack");
    if (pack) {
      if (pack[0] === "lite" || pack[0] === "full") d.pack = pack[0];
      else out.error ??= a;
      return pack[1];
    }
    const url = valueOf("--url");
    if (url) {
      d.url = url[0];
      return url[1];
    }
    if (a === "--prune") d.prune = true;
    else if (a.startsWith("-")) out.error ??= a;
    else if (!d.sub) d.sub = a;
    else out.error ??= a;
    return 1;
  },
});
