// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Working without the ERI server (SPEC §782): what the CLI needs to know about the model sources that do not need it.
 *
 * `otherSource` answers «is there a way to run a model that is not the ERI server?»: a local model (`eri login --local`),
 * an endpoint of the person's in Pi's `models.json`, or a provider key (an environment variable, `auth.json`, the system
 * keychain through the `auth.json` entry `eri key set` writes). It reads files and the environment and never a key's value.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { API_PROVIDERS, hasKey } from "./model-sources.ts";
import { readConfig } from "./store.ts";

type Raw = Record<string, unknown>;
const obj = (v: unknown): Raw => (v && typeof v === "object" && !Array.isArray(v) ? (v as Raw) : {});
function readJson(path: string): Raw {
  try {
    return obj(JSON.parse(readFileSync(path, "utf8")));
  } catch {
    return {};
  }
}

/** A model source other than the ERI server, ready to use. */
export function otherSource(dir: string, env: NodeJS.ProcessEnv): "local" | "endpoint" | "api" | null {
  if (readConfig(dir).local) return "local";
  const providers = obj(readJson(join(dir, "models.json")).providers);
  if (Object.values(providers).some((p) => typeof obj(p).baseUrl === "string")) return "endpoint";
  return API_PROVIDERS.some((p) => hasKey(p.id, dir, env)) ? "api" : null;
}

/** `ERI_OFFLINE=1` (also Pi's `--offline` / `PI_OFFLINE`): do not ask the ERI server anything. */
export function offlineRequested(piArgs: readonly string[], env: NodeJS.ProcessEnv): boolean {
  const on = (v: string | undefined) => ["1", "true", "yes"].includes((v ?? "").toLowerCase());
  return piArgs.includes("--offline") || on(env.PI_OFFLINE) || on(env.ERI_OFFLINE);
}
