// SPDX-License-Identifier: MPL-2.0
/**
 * The version of the Pi engine this install runs on, WITHOUT loading Pi.
 *
 * Importing `@earendil-works/pi-coding-agent` costs a few hundred milliseconds at start-up, and `eri --version`,
 * `eri about` and every non-agent command only need to print this string. Pi's own `VERSION` is read from its
 * `package.json`; so is this, found by resolving the package's entry point and walking up (the package's `exports`
 * map does not expose `package.json`).
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const PI_PACKAGE = "@earendil-works/pi-coding-agent";

function read(): string {
  try {
    let dir = dirname(fileURLToPath(import.meta.resolve(PI_PACKAGE)));
    for (let i = 0; i < 6; i++) {
      try {
        const pkg = JSON.parse(readFileSync(join(dir, "package.json"), "utf8")) as { name?: string; version?: string };
        if (pkg.name === PI_PACKAGE) return pkg.version || "0.0.0";
      } catch {
        /* no package.json at this level */
      }
      dir = dirname(dir);
    }
  } catch {
    /* Pi not resolvable: the same fallback as Pi's own VERSION */
  }
  return "0.0.0";
}

export const PI_VERSION: string = read();
