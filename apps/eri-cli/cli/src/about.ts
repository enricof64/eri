// SPDX-License-Identifier: MPL-2.0
/**
 * `eri about` and `eri --version --verbose` (SPEC §481): what eri is built on and under which licences.
 * Pi is a dependency, never forked: the credit and the licence texts the MIT licence asks for live here, in
 * `third-party/` of the package, in THIRD_PARTY_NOTICES.md of the repository, and are never removed.
 */
import { registerCommand } from "./registry.ts";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { Lang } from "@enricof64/eri-pi/lite";

export interface AboutFacts {
  eriVersion: string;
  eriPiVersion: string;
  piVersion: string;
}

const T = {
  it: {
    what: "ERI Code nel terminale, la CLI di ERI Brain. MPL-2.0 (LICENSE e NOTICE del repository ERI).",
    built: "Costruito su Pi {pi} ({repo}), licenza MIT, © 2025 Mario Zechner (Earendil Works). Pi è una dipendenza, non una copia modificata.",
    advisor: "Il consulente è pi-advisor 0.3.0 di RimuruW (MIT), incluso con la sua licenza.",
    texts: "I testi delle licenze: `eri about --license`; l'elenco completo è THIRD_PARTY_NOTICES.md nel repository di ERI.",
    source: "Codice sorgente corrispondente: {src}",
  },
  en: {
    what: "ERI Code in your terminal, the CLI of ERI Brain. MPL-2.0 (LICENSE and NOTICE of the ERI repository).",
    built: "Built on Pi {pi} ({repo}), MIT licence, © 2025 Mario Zechner (Earendil Works). Pi is a dependency, not a modified copy.",
    advisor: "The advisor is pi-advisor 0.3.0 by RimuruW (MIT), included with its licence.",
    texts: "The licence texts: `eri about --license`; the full list is THIRD_PARTY_NOTICES.md in the ERI repository.",
    source: "Corresponding source code: {src}",
  },
} as const;

/** Where the corresponding source of ERI is offered (a courtesy link: MPL-2.0 does not require it for a network service); `ERI_SOURCE_URL` points a fork at its own copy. */
export const SOURCE_URL = (process.env.ERI_SOURCE_URL || "").trim() || "https://github.com/enricof64/eri";

export const PI_REPO = "https://github.com/earendil-works/pi";

export function aboutText(f: AboutFacts, lang: Lang): string {
  const s = T[lang];
  return [
    `eri ${f.eriVersion} (eri-pi ${f.eriPiVersion})`,
    s.what,
    "",
    s.built.replace("{pi}", f.piVersion).replace("{repo}", PI_REPO),
    s.advisor,
    s.texts,
    s.source.replace("{src}", SOURCE_URL),
    "",
  ].join("\n");
}

/** The licence texts shipped in the package (`third-party/`), or null when this install lacks them. */
export function licenseTexts(dir: string = join(dirname(fileURLToPath(import.meta.url)), "..", "third-party")): string | null {
  const files = [
    ["Pi (@earendil-works/pi-coding-agent, @earendil-works/pi-tui)", "pi-LICENSE"],
    ["pi-advisor", "pi-advisor-LICENSE"],
  ] as const;
  const out: string[] = [];
  for (const [name, f] of files) {
    const p = join(dir, f);
    if (existsSync(p)) out.push(`=== ${name} ===\n\n${readFileSync(p, "utf8").trim()}\n`);
  }
  return out.length ? out.join("\n") : null;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "about",
  order: 6,
  desc: "what eri is built on",
  flags: [{ name: "--license" }],
  help: {
    it: `uso: eri about [--license]
  Versione, crediti e licenze (compreso Pi, MIT).`,
    en: `usage: eri about [--license]
  Version, credits and licences (including Pi, MIT).`,
  },
  parse: ({ argv, i, out }) => {
    if (argv[i] === "--license" || argv[i] === "--licence") out.license = true;
    else out.error ??= argv[i];
    return 1;
  },
});
