// SPDX-License-Identifier: AGPL-3.0-only
/** The `copy:` flag (SPEC 781.7), same rules as docs-index/docs_index/licence.py. Conservative: unknown means no. */

export type CopyFlag = "ok" | "ask" | "no";
const OK = ["apache", "mit", "bsd", "isc", "cc0", "public domain", "psf", "python software foundation", "mpl-2", "0bsd", "unlicense", "postgresql licence", "postgresql license", "ofl"];

export function copyFlag(licence: string | null | undefined): CopyFlag {
  const lic = (licence ?? "").trim().toLowerCase();
  if (!lic || lic.includes("proprietary") || lic.includes("unknown") || lic.includes("local_only")) return "no";
  if (/cc[ -]by-sa (2\.\d|3\.0|1\.0)/.test(lic)) return "no";
  if (lic.includes("cc by-sa 4.0") || lic.includes("cc by 4.0") || lic.includes("cc by 3.0") || lic.includes("ietf trust")) return "ask";
  if (lic.includes("cc by-sa") || lic.includes("gpl") || lic.includes("gfdl") || lic.includes("cc-by-sa")) return "no";
  return OK.some((k) => lic.includes(k)) ? "ok" : "no";
}
