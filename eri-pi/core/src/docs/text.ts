// SPDX-License-Identifier: AGPL-3.0-only
/** Excerpt helpers of the docs pack (port of docs-index/docs_index/textconv.py: same windows, same caps). */

const FENCE = /(```[\s\S]*?```)/g;

export function truncateKeepCode(text: string, limit: number): string {
  if (text.length <= limit) return text;
  let cut = text.slice(0, limit);
  const nl = Math.max(cut.lastIndexOf("\n\n"), cut.lastIndexOf("\n"), cut.lastIndexOf(". "));
  if (nl > limit * 0.6) cut = cut.slice(0, nl + 1);
  cut = cut.replace(/\s+$/, "");
  if ((cut.match(/```/g) ?? []).length % 2 === 1) {
    const i = cut.lastIndexOf("```");
    if (cut.slice(i).replace(/[`\n ]/g, "").length < 12) cut = cut.slice(0, i).replace(/\s+$/, "");
    else cut += "\n```";
  }
  return `${cut} ...`;
}

function atoms(text: string): string[] {
  const out: string[] = [];
  for (const part of text.split(FENCE)) {
    if (part.startsWith("```")) out.push(part);
    else for (const para of part.split(/\n{2,}/)) if (para.trim()) out.push(para.trim());
  }
  return out;
}

function capCode(text: string, limit: number): string {
  const shrunk = text.replace(FENCE, (m) => {
    const lines = m.split("\n");
    return lines.length > 10 ? [...lines.slice(0, 9), "...", "```"].join("\n") : m;   // fence + 8 lines + fence
  });
  return shrunk.length <= limit ? shrunk : truncateKeepCode(shrunk, limit);
}

/** The excerpt (at most `limit` characters) with the best overlap with the query terms; code counts up to 8 lines. */
export function bestWindow(text: string, terms: readonly string[], limit = 550): string {
  const ts = new Set(terms.filter((t) => t.length > 2).map((t) => t.toLowerCase()));
  text = text.trim();
  if (text.length <= limit) return capCode(text, limit);
  const as = atoms(text);
  let best = as[0] ?? text.slice(0, limit);
  let bestScore = -1;
  for (let i = 0; i < as.length; i++) {
    let win = "";
    for (let j = i; j < as.length; j++) {
      const nxt = win ? `${win}\n\n${as[j]}` : as[j];
      if (nxt.length > limit && win) break;
      win = nxt;
      if (win.length >= limit) break;
    }
    const low = win.toLowerCase();
    let score = -0.001 * i;
    for (const t of ts) if (low.includes(t)) score += 1;
    if (score > bestScore) [best, bestScore] = [win, score];
  }
  return capCode(best.length > limit ? truncateKeepCode(best, limit) : best, limit);
}

const STOP = new Set("the a an of to in is are how do does what why can i my and or for with on it this that be from as by at use using when".split(" "));
const WORD = /[A-Za-z_#+][A-Za-z0-9_#+]*|\d+(?:\.\d+)*/g;
const CAMEL = /(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/;

export function queryTerms(q: string): string[] {
  const out: string[] = [];
  for (const w of q.match(WORD) ?? []) {
    const parts = [w, ...(CAMEL.test(w) ? w.split(CAMEL).filter((p) => p.length > 2) : [])];
    for (const p0 of parts) {
      const p = p0.toLowerCase();
      if (!STOP.has(p) && !out.includes(p)) out.push(p);
    }
  }
  return out.slice(0, 24);
}

export function ftsMatch(terms: readonly string[]): string {
  return terms
    .map((t) => t.replace(/"/g, ""))
    .filter(Boolean)
    .map((t) => (t.length >= 4 && /^[A-Za-z]+$/.test(t) ? `"${t}"*` : `"${t}"`))
    .join(" OR ");
}
