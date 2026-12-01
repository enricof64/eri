// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The process environment Pi starts with when it runs as `eri`. Applied
 * before Pi is imported (main.ts), so nothing in Pi reads the old values.
 *
 * - Pi's agent directory is eri's (`~/.eri/agent`, or ERI_CODING_AGENT_DIR):
 *   a person's own `pi` setup (PI_CODING_AGENT_DIR, ~/.pi) is never used or
 *   touched. For the npm package this is how the rename works; `piConfig`
 *   in a package.json is read only next to a compiled binary (M2).
 * - No version check against pi.dev and no Pi telemetry: eri has its own
 *   release channel, and ERI does not report usage to third parties.
 * - ERI_TOKEN is taken out of the environment: the agent's shell tools
 *   inherit the environment, and a model must never be able to read the token.
 */
import { agentDir } from "./store.ts";

export interface PreparedEnv {
  /** The token from ERI_TOKEN, if any (now removed from the environment). */
  envToken: string | null;
}

export function prepareEnv(env: NodeJS.ProcessEnv): PreparedEnv {
  env.PI_CODING_AGENT_DIR = agentDir(env);
  if (env.ERI_CODING_AGENT_SESSION_DIR) env.PI_CODING_AGENT_SESSION_DIR = env.ERI_CODING_AGENT_SESSION_DIR;
  else delete env.PI_CODING_AGENT_SESSION_DIR;
  env.PI_SKIP_VERSION_CHECK = "1";
  env.PI_TELEMETRY = "0";
  const envToken = env.ERI_TOKEN?.trim() || null;
  delete env.ERI_TOKEN;
  return { envToken };
}
