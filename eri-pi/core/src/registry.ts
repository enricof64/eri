// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The module registry of the eri extension (SPEC §791). A feature that only needs `pi`, the language, the environment and
 * the options is a MODULE: it registers itself here, from its own file, with the phase and the order in which it must be
 * installed; `createEriExtension` installs the modules of each phase and holds no line per feature. A feature that needs
 * the shared state of the extension (approvals, remote control, the brain) still lives in index.ts.
 *
 * Phases are the places of index.ts where modules run: `guards` is before the approvals (a hook that blocks spares the
 * question; it never answers it), `session` is after the shared features (advisor, budget) and before the slash commands. Add a phase only when a module truly needs another place.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import type { EriExtensionOptions } from "./index.ts";

export type Phase = "guards" | "session";

export interface ModuleCtx {
  pi: ExtensionAPI;
  o: EriExtensionOptions;
  lang: Lang;
  env: NodeJS.ProcessEnv;
  agentDir: string;
  /** The permission mode now (approvals), for modules that must not act in Bypass. */
  mode?: () => string;
}

export interface EriModule {
  name: string;
  phase: Phase;
  /** Lower first within the phase (handlers of one event run in install order). */
  order: number;
  install: (c: ModuleCtx) => void;
}

const mods = new Map<string, EriModule>();

export function registerModule(m: EriModule): void {
  if (mods.has(m.name)) throw new Error(`module ${m.name} registered twice`);
  mods.set(m.name, m);
}

export function modulesOf(phase: Phase): EriModule[] {
  return [...mods.values()].filter((m) => m.phase === phase).sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
}

export function installModules(phase: Phase, c: ModuleCtx): void {
  for (const m of modulesOf(phase)) m.install(c);
}
