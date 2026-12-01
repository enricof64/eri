// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The few strings the M0 header shows, in Italian and English. The wording is
 * the web's ERI Code banner (`tab.chat.code.banner.*` in
 * mem0-dashboard/locales); from M1 the locales are generated from those keys
 * instead of being repeated here (plan §4, i18n). Until then a test keeps the
 * shared keys (hello, project, model, access) equal to the dashboard's.
 */
export type Lang = "it" | "en";

const STRINGS = {
  it: {
    hello: "pronto quando vuoi",
    project: "progetto",
    model: "modello",
    access: "accesso",
    local: "locale",
    noModel: "nessuno: eri login",
    hints: "/ comandi · /hotkeys tasti · Esc interrompe",
  },
  en: {
    hello: "ready when you are",
    project: "project",
    model: "model",
    access: "access",
    local: "local",
    noModel: "none: eri login",
    hints: "/ commands · /hotkeys keys · Esc interrupts",
  },
} as const;

export type StringKey = keyof (typeof STRINGS)["en"];

/** `--lang`, then `ERI_LANG`, then the locale variables; Italian only when asked for. */
export function detectLang(env: NodeJS.ProcessEnv, override?: string): Lang {
  for (const v of [override, env.ERI_LANG, env.LC_ALL, env.LC_MESSAGES, env.LANG]) {
    if (!v) continue;
    return v.toLowerCase().startsWith("it") ? "it" : "en";
  }
  return "en";
}

export function t(lang: Lang, key: StringKey): string {
  return STRINGS[lang][key];
}
