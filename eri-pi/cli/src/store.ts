// SPDX-License-Identifier: AGPL-3.0-only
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
import type { Roles } from "@enricof64/eri-pi";

export interface EriConfig {
  /** The ERI server (brain-assist), when logged in to one: `https://assist.example.com`. */
  server?: string;
  /** OpenAI-compatible endpoint of ERI's models (`…/v1`): the server's `/v1/code/llm/v1`, or a raw endpoint. */
  baseUrl?: string;
  /** Model a new session starts with, when the endpoint offers it. */
  model?: string;
  /** Personal data (memories, tasks, notes, calendar, remember) offered to the terminal: off unless the person turned it on (SPEC §482). */
  brainPersonal?: boolean;
  /** The work space the shell commands (`eri ask|task|note|agenda`) use by default (SPEC §483). */
  space?: string;
  /** The `latest.json` of this eri, when the profile has no ERI server (a raw endpoint): checked for the update notice and `eri update`. https only. */
  updateUrl?: string;
  /** The one-time confirmation of `--personal` was given (SPEC §483). */
  personalConfirmed?: boolean;
  /** The person's own commit trailers, added to the system prompt (`eri profile set-trailers`); empty by default. */
  commitTrailers?: string[];
  /** The model for each job: plan (Plan mode), execute, review (`eri profile set-role`); a role not set changes nothing. */
  roles?: Roles;
  /** A model on this machine or network, no ERI server (`eri login --local`): Pi's provider `local` in models.json. */
  local?: { baseUrl: string; model: string };
}

/**
 * The roles of core/src/roles.ts, kept here because this file loads before Pi may be imported (importing the package's
 * index here changes what Pi calls itself); cli/test/profile.test.ts checks that the two agree.
 */
export const ROLE_NAMES = ["plan", "execute", "review"] as const;
export const isRole = (x: string): x is (typeof ROLE_NAMES)[number] => (ROLE_NAMES as readonly string[]).includes(x);
export function parseRoles(v: unknown): Roles {
  const out: Roles = {};
  if (!v || typeof v !== "object" || Array.isArray(v)) return out;
  for (const r of ROLE_NAMES) {
    const id = (v as Record<string, unknown>)[r];
    if (typeof id === "string" && /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$/.test(id)) out[r] = id;
  }
  return out;
}

/** One trailer line: `Token: value`, a single line. */
export const TRAILER_RE = /^[A-Za-z][A-Za-z0-9-]*: \S[^\r\n]{0,198}$/;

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

// ── profiles (SPEC §484) ────────────────────────────────────────────────────────────────────────
// `eri.json` = the DEFAULT profile at the top level (so nothing written by an earlier eri changes), `profiles` = the
// named ones, `active` = the one used when nothing says otherwise. The token of a named profile lives in the same
// 0600 credentials file (`profiles.<name>`), the default one stays `token`. A profile is one server, one person (its
// token), one space: a session is never mixed across them.

export const DEFAULT_PROFILE = "default";
export const PROFILE_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;
const FIELDS = ["server", "baseUrl", "model", "space", "local", "updateUrl", "commitTrailers", "roles"] as const;

let current: string | null = null;

/** The profile every store function works on for this run; `null` = the file's `active`, else the default. */
export function useProfile(name: string | null): void {
  current = name;
}

type Raw = Record<string, unknown>;
const obj = (v: unknown): Raw => (v && typeof v === "object" && !Array.isArray(v) ? (v as Raw) : {});

function rawConfig(dir: string): Raw {
  return obj(readJson(configPath(dir)));
}

export function listProfiles(dir: string): string[] {
  const r = rawConfig(dir);
  return [DEFAULT_PROFILE, ...Object.keys(obj(r.profiles)).filter((k) => PROFILE_RE.test(k) && k !== DEFAULT_PROFILE).sort()];
}

export function profileExists(dir: string, name: string): boolean {
  return name === DEFAULT_PROFILE || Object.prototype.hasOwnProperty.call(obj(rawConfig(dir).profiles), name);
}

/** The profile in force: this run's, else the file's `active` (when it still exists), else the default. */
export function activeProfile(dir: string): string {
  if (current) return current;
  const a = rawConfig(dir).active;
  return typeof a === "string" && PROFILE_RE.test(a) && profileExists(dir, a) ? a : DEFAULT_PROFILE;
}

function entry(raw: Raw, name: string): Raw {
  return name === DEFAULT_PROFILE ? raw : obj(obj(raw.profiles)[name]);
}

function clean(e: Raw): EriConfig {
  const out: EriConfig = {};
  for (const k of ["server", "baseUrl", "model", "updateUrl"] as const) {
    if (typeof e[k] === "string" && e[k]) out[k] = e[k] as string;
  }
  if (typeof e.space === "string" && /^[A-Za-z0-9_:-]{1,80}$/.test(e.space)) out.space = e.space;
  if (Array.isArray(e.commitTrailers)) {
    const t = e.commitTrailers.filter((x): x is string => typeof x === "string" && TRAILER_RE.test(x)).slice(0, 10);
    if (t.length) out.commitTrailers = t;
  }
  const roles = parseRoles(e.roles);
  if (Object.keys(roles).length) out.roles = roles;
  const lo = obj(e.local);
  if (typeof lo.baseUrl === "string" && lo.baseUrl && typeof lo.model === "string" && lo.model) out.local = { baseUrl: lo.baseUrl, model: lo.model };
  if (e.brainPersonal === true) out.brainPersonal = true;
  if (e.personalConfirmed === true) out.personalConfirmed = true;
  return out;
}

export function readConfig(dir: string, profile?: string): EriConfig {
  const raw = rawConfig(dir);
  return clean(entry(raw, profile ?? activeProfile(dir)));
}

/**
 * Save the active profile's settings (merged over what it had; a key set to `undefined` is removed). Moving a profile to
 * ANOTHER server drops what was granted for the old one: the personal switch, the confirmation and the space.
 */
export function writeConfig(dir: string, config: EriConfig, profile?: string): void {
  ensureDir(dir);
  const name = profile ?? activeProfile(dir);
  const raw = rawConfig(dir);
  const before = clean(entry(raw, name));
  const moved = typeof config.server === "string" && !!before.server && config.server !== before.server;
  const merged: Raw = { ...(moved ? { ...before, brainPersonal: undefined, personalConfirmed: undefined, space: undefined } : before), ...config };
  const out: Raw = {};
  for (const [k, v] of Object.entries(merged)) if (v !== undefined && v !== false) out[k] = v;
  if (name === DEFAULT_PROFILE) {
    const rest: Raw = { ...raw };
    for (const k of [...FIELDS, "brainPersonal", "personalConfirmed"]) delete rest[k];
    writeJson(configPath(dir), { ...out, ...rest }, 0o644);
  } else {
    writeJson(configPath(dir), { ...raw, profiles: { ...obj(raw.profiles), [name]: out } }, 0o644);
  }
}

export function setActive(dir: string, name: string): void {
  ensureDir(dir);
  writeJson(configPath(dir), { ...rawConfig(dir), active: name === DEFAULT_PROFILE ? undefined : name }, 0o644);
}

/** Forget a named profile and its token. The default profile is cleared by `eri logout`, not removed. */
export function removeProfile(dir: string, name: string): boolean {
  const raw = rawConfig(dir);
  const profiles = { ...obj(raw.profiles) };
  if (!(name in profiles)) return false;
  delete profiles[name];
  writeJson(configPath(dir), { ...raw, profiles: Object.keys(profiles).length ? profiles : undefined, active: raw.active === name ? undefined : raw.active }, 0o644);
  const c = obj(readJson(credentialsPath(dir)));
  const tokens = { ...obj(c.profiles) };
  if (name in tokens) {
    delete tokens[name];
    writeJson(credentialsPath(dir), { ...c, profiles: Object.keys(tokens).length ? tokens : undefined }, 0o600);
  }
  return true;
}

export function readToken(dir: string, profile?: string): string | null {
  const name = profile ?? activeProfile(dir);
  const c = obj(readJson(credentialsPath(dir)));
  const t = name === DEFAULT_PROFILE ? c.token : obj(c.profiles)[name];
  return typeof t === "string" && t ? t : null;
}

export function writeToken(dir: string, token: string, profile?: string): void {
  ensureDir(dir);
  const name = profile ?? activeProfile(dir);
  const c = obj(readJson(credentialsPath(dir)));
  writeJson(credentialsPath(dir), name === DEFAULT_PROFILE ? { ...c, token } : { ...c, profiles: { ...obj(c.profiles), [name]: token } }, 0o600);
}

/** True when a stored token was removed. */
export function deleteToken(dir: string, profile?: string): boolean {
  const p = credentialsPath(dir);
  if (!existsSync(p)) return false;
  const name = profile ?? activeProfile(dir);
  const c = obj(readJson(p));
  const had = name === DEFAULT_PROFILE ? typeof c.token === "string" && !!c.token : typeof obj(c.profiles)[name] === "string";
  if (!had) return false;
  if (name === DEFAULT_PROFILE) {
    const { token: _t, ...rest } = c;
    if (Object.keys(rest).length) writeJson(p, rest, 0o600);
    else rmSync(p, { force: true });
  } else {
    const tokens = { ...obj(c.profiles) };
    delete tokens[name];
    writeJson(p, { ...c, profiles: Object.keys(tokens).length ? tokens : undefined }, 0o600);
  }
  return true;
}

/** The credentials file is readable by others (a copy, a restore): `eri` warns, Pi's auth.json rule. */
export function credentialsTooOpen(dir: string, platform: NodeJS.Platform = process.platform): boolean {
  // Windows has no POSIX mode bits: stat reports 0o666 for every file, so the check would always cry wolf
  if (platform === "win32") return false;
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
