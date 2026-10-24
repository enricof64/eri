/**
 * Where `eri` keeps its own state, inside Pi's agent directory (`~/.eri/agent`,
 * or ERI_CODING_AGENT_DIR):
 *   eri.json              the endpoint and the preferred model (no secret)
 *   eri-credentials.json  the bearer token, mode 0600 in a 0700 directory
 *
 * The token sits in its own file, not in Pi's auth.json: the CLI decides the
 * precedence (ERI_TOKEN over the stored login) and Pi never resolves it as a
 * `$ENV` or `!command` value. From M1 the OS keychain is the first choice and
 * this file the fallback (plan §5, decision 9; Termux: file only).
 */
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

export interface EriConfig {
  /** The ERI server (brain-assist), when logged in to one: `https://assist.example.com`. */
  server?: string;
  /** OpenAI-compatible endpoint of ERI's models (`…/v1`): the server's `/v1/code/llm/v1`, or a raw endpoint. */
  baseUrl?: string;
  /** Model a new session starts with, when the endpoint offers it. */
  model?: string;
}

interface Credentials {
  token: string;
}

/** Pi's agent directory for eri: ERI_CODING_AGENT_DIR, else ~/.eri/agent. */
export function agentDir(env: NodeJS.ProcessEnv = process.env): string {
  return env.ERI_CODING_AGENT_DIR || join(env.HOME || homedir(), ".eri", "agent");
}

const configPath = (dir: string) => join(dir, "eri.json");
const credentialsPath = (dir: string) => join(dir, "eri-credentials.json");

function readJson(path: string): unknown {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return null;
  }
}

/** Write via a temporary file and a rename: a crash never leaves half a file. */
function writeJson(path: string, value: unknown, mode: number): void {
  const tmp = `${path}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(value, null, 2)}\n`, { mode });
  chmodSync(tmp, mode); // the umask may have narrowed `mode`, never widened it: set it exactly
  renameSync(tmp, path);
}

function ensureDir(dir: string): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
}

export function readConfig(dir: string): EriConfig {
  const raw = readJson(configPath(dir)) as Record<string, unknown> | null;
  if (!raw || typeof raw !== "object") return {};
  const out: EriConfig = {};
  for (const k of ["server", "baseUrl", "model"] as const) {
    if (typeof raw[k] === "string" && raw[k]) out[k] = raw[k] as string;
  }
  return out;
}

export function writeConfig(dir: string, config: EriConfig): void {
  ensureDir(dir);
  writeJson(configPath(dir), { server: config.server, baseUrl: config.baseUrl, model: config.model }, 0o644);
}

export function readToken(dir: string): string | null {
  const raw = readJson(credentialsPath(dir)) as Partial<Credentials> | null;
  return raw && typeof raw.token === "string" && raw.token ? raw.token : null;
}

export function writeToken(dir: string, token: string): void {
  ensureDir(dir);
  writeJson(credentialsPath(dir), { token } satisfies Credentials, 0o600);
}

/** True when a stored token was removed. */
export function deleteToken(dir: string): boolean {
  const p = credentialsPath(dir);
  if (!existsSync(p)) return false;
  rmSync(p, { force: true });
  return true;
}

/** The credentials file is readable by others (a copy, a restore): `eri` warns, Pi's auth.json rule. */
export function credentialsTooOpen(dir: string): boolean {
  try {
    return (statSync(credentialsPath(dir)).mode & 0o077) !== 0;
  } catch {
    return false;
  }
}

/** Pi's settings already choose a default provider: `eri` then leaves the model choice to Pi. */
export function piHasDefaultProvider(dir: string): boolean {
  const s = readJson(join(dir, "settings.json")) as { defaultProvider?: unknown } | null;
  return !!s && typeof s.defaultProvider === "string" && s.defaultProvider !== "";
}

export const CREDENTIALS_FILE = "eri-credentials.json";
