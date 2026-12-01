#!/usr/bin/env node
// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The `eri` executable. The environment is set up before Pi is imported
 * (env.ts), then run.ts takes over.
 */
import { prepareEnv } from "./env.ts";
import { adoptEriIdentity } from "./identity.ts";

// what Pi's own `setupCli()` does for the `pi` binary (not exported)
process.title = "eri";
process.env.PI_CODING_AGENT = "true";
process.env.AI_AGENT = "eri";
process.emitWarning = () => {};
const { envToken } = prepareEnv(process.env);
adoptEriIdentity(process.env);
const { run } = await import("./run.ts");
const code = await run(process.argv.slice(2), {
  stdin: process.stdin,
  stdout: process.stdout,
  stderr: process.stderr,
  env: process.env,
  envToken,
});
process.exitCode = code;
