// SPDX-License-Identifier: MPL-2.0
/** Values the CLI needs before (and often without) loading Pi: kept apart from `index.ts`, which loads it. */
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

/** This package's version (`eri_pi_version`, plan §2). */
export const ERI_PI_VERSION: string = (createRequire(import.meta.url)("../package.json") as { version: string }).version;

/** The `eri-dark` / `eri-light` themes (Pi's own, with the orb v2 palette as accent). */
export const THEMES_DIR = fileURLToPath(new URL("../themes", import.meta.url));
export const ERI_THEME_SETTING = "eri-light/eri-dark";
