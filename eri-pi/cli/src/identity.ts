// SPDX-License-Identifier: AGPL-3.0-only
/**
 * What Pi calls itself, made ours without a fork (SPEC §481).
 *
 * Pi reads its own name and its config folder from the `piConfig` of the
 * package.json it starts from, and lets `PI_PACKAGE_DIR` point at another
 * package directory. So at start eri builds a small directory beside its own
 * state (`~/.eri/agent/.runtime/`): Pi's package.json with `piConfig` set to
 * `{name: "eri", configDir: ".eri"}` (name, version and everything else are
 * Pi's, untouched) and a symlink for every other entry of Pi's real package
 * (`dist`, `docs`, `examples`, `README.md`, a nested `node_modules` if there is one, …). Pi's help, hints and messages
 * then say `eri`, its project-local folder is `.eri/` and its agent-dir
 * variables are `ERI_CODING_AGENT_DIR` / `ERI_CODING_AGENT_SESSION_DIR`, which
 * eri already used. Nothing of Pi's code or licence is changed or hidden:
 * `eri about` and `eri --version` credit it.
 *
 * Failure is harmless: without the directory Pi simply keeps calling itself
 * `pi` (a read-only home, a platform without symlinks).
 */
import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, readlinkSync, renameSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { agentDir } from "./store.ts";

export const PI_PACKAGE = "@earendil-works/pi-coding-agent";
export const ERI_PI_CONFIG = { name: "eri", configDir: ".eri" } as const;

/** Pi's real package directory (the folder holding its package.json). */
export function piPackageDir(resolve: (spec: string) => string = (s) => import.meta.resolve(s)): string | null {
  try {
    let dir = dirname(fileURLToPath(resolve(PI_PACKAGE)));
    for (let i = 0; i < 6; i++, dir = dirname(dir)) {
      const pj = join(dir, "package.json");
      if (existsSync(pj) && (JSON.parse(readFileSync(pj, "utf8")) as { name?: string }).name === PI_PACKAGE) return dir;
    }
  } catch {
    // not resolvable: no identity change
  }
  return null;
}

/** The package.json eri hands to Pi: Pi's own with `piConfig` replaced. */
export function identityManifest(pi: Record<string, unknown>): Record<string, unknown> {
  return { ...pi, piConfig: { ...((pi.piConfig as object | undefined) ?? {}), ...ERI_PI_CONFIG } };
}

/** Build (or refresh) the runtime directory; returns its path, or null when it could not be made. */
export function buildRuntimeDir(agent: string, realPkg: string): string | null {
  try {
    const want = `${JSON.stringify(identityManifest(JSON.parse(readFileSync(join(realPkg, "package.json"), "utf8"))), null, 2)}\n`;
    const dir = join(agent, ".runtime");
    const entries = readdirSync(realPkg).filter((n) => n !== "package.json");
    const fresh = () => {
      try {
        return (
          readFileSync(join(dir, "package.json"), "utf8") === want &&
          entries.every((n) => lstatSync(join(dir, n)).isSymbolicLink() && readlinkSync(join(dir, n)) === join(realPkg, n))
        );
      } catch {
        return false;
      }
    };
    if (fresh()) return dir;
    // a new directory beside the old one, then a rename: two eri starting together never see half of it
    const tmp = `${dir}.${process.pid}.tmp`;
    rmSync(tmp, { recursive: true, force: true });
    mkdirSync(tmp, { recursive: true, mode: 0o700 });
    writeFileSync(join(tmp, "package.json"), want);
    for (const n of entries) symlinkSync(join(realPkg, n), join(tmp, n));
    rmSync(dir, { recursive: true, force: true });
    try {
      renameSync(tmp, dir);
    } catch {
      rmSync(tmp, { recursive: true, force: true });
      if (!fresh()) return null; // lost a race to another start that built it: fine if it is right
    }
    return dir;
  } catch {
    return null;
  }
}

/** Called once, before Pi is imported. Sets `PI_PACKAGE_DIR` when the runtime directory exists. */
export function adoptEriIdentity(env: NodeJS.ProcessEnv, realPkg: string | null = piPackageDir()): string | null {
  delete env.PI_PACKAGE_DIR; // a person's own pi setup is never ours
  if (!realPkg) return null;
  const agent = agentDir(env);
  const dir = buildRuntimeDir(agent, realPkg);
  if (!dir) return null;
  env.PI_PACKAGE_DIR = dir;
  // with the name `eri` these are the variables Pi itself reads
  env.ERI_CODING_AGENT_DIR = agent;
  return dir;
}
