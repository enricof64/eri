// SPDX-License-Identifier: AGPL-3.0-only
/**
 * API keys of the person's own providers, kept in the system's secret store (SPEC §777).
 *
 *   macOS    the login Keychain, through `/usr/bin/security`
 *   Linux    the Secret Service (GNOME Keyring, KWallet), through `secret-tool`
 *   else     a file: Pi's own `auth.json`, mode 0600 in the 0700 agent directory (Termux, Windows, a Linux
 *            session with no D-Bus). Said plainly by `eri key status`, never silent.
 *
 * How Pi gets the key: Pi accepts `"key": "!command"` in `auth.json` and runs the command when it first needs the
 * credential (docs/providers.md, «Load an API key from a command»). eri writes that entry; the secret therefore
 * never sits in a file of eri's, never in the environment of a child process (no `ANTHROPIC_API_KEY=` for the
 * bash tool to inherit) and never in a command line:
 *
 *   - storing sends the key on STDIN (`security -i`, `secret-tool store`), so `ps` does not show it;
 *   - the key is read from the terminal without echo, or from stdin (`--stdin`), never from an argument;
 *   - `eri key` has no command that prints a key. The policy (core/src/policy.ts) also refuses the model's own
 *     `security find-generic-password` / `secret-tool lookup`, which would put one in the transcript.
 *
 * What eri records in `eri-keys.json` (no secret): which provider has a key and where, so `eri key status` and
 * `eri doctor` can say «Anthropic: Keychain» without touching the store.
 */
import { spawn } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { API_PROVIDERS, apiProvider } from "./model-sources.ts";

export type Backend = "keychain" | "secret-service" | "file";

/** The providers a key may be stored for: the one table of model-sources.ts (Pi's ids, `docs/providers.md`). */
export const KEY_PROVIDERS = API_PROVIDERS;
export const isKeyProvider = (id: string): boolean => apiProvider(id) !== undefined;

/** The service name in the keychain. */
export const SERVICE = "eri-pi";

/**
 * What a key may contain. The set every provider's keys fit (letters, digits and `. _ ~ + / = : -`) and that needs no
 * quoting anywhere it travels: the `security -i` line, the shell command Pi runs for the file-less read.
 */
const KEY_RE = /^[A-Za-z0-9][A-Za-z0-9._~+/=:-]{7,511}$/;
export const isValidKey = (k: string): boolean => KEY_RE.test(k);

export interface RunResult {
  code: number | null;
  stdout: string;
  /** The command was not found / could not start. */
  missing?: boolean;
}
/** Runs a program with `input` on its stdin. Replaced in tests: nothing in the unit tests touches a real keychain. */
export type Runner = (cmd: string, args: readonly string[], input?: string) => Promise<RunResult>;

export const realRunner: Runner = (cmd, args, input) =>
  new Promise((resolve) => {
    let out = "";
    let done = false;
    const finish = (r: RunResult) => {
      if (!done) {
        done = true;
        resolve(r);
      }
    };
    try {
      const child = spawn(cmd, [...args], { stdio: ["pipe", "pipe", "ignore"] });
      const timer = setTimeout(() => {
        child.kill("SIGKILL");
        finish({ code: null, stdout: "" });
      }, 15_000);
      child.stdout.on("data", (d: Buffer) => (out += d));
      child.on("error", (e: NodeJS.ErrnoException) => {
        clearTimeout(timer);
        finish({ code: null, stdout: "", missing: e.code === "ENOENT" });
      });
      child.on("close", (code) => {
        clearTimeout(timer);
        finish({ code, stdout: out });
      });
      child.stdin.on("error", () => {});
      child.stdin.end(input ?? "");
    } catch {
      finish({ code: null, stdout: "", missing: true });
    }
  });

/** The command Pi runs to read the key (`auth.json`: `!…`). It prints the key and nothing else. */
export function readCommand(backend: Exclude<Backend, "file">, provider: string): string {
  return backend === "keychain"
    ? `security find-generic-password -s ${SERVICE} -a ${provider} -w`
    : `secret-tool lookup service ${SERVICE} account ${provider}`;
}

type Raw = Record<string, unknown>;
const obj = (v: unknown): Raw => (v && typeof v === "object" && !Array.isArray(v) ? (v as Raw) : {});
function readJson(path: string): Raw {
  try {
    return obj(JSON.parse(readFileSync(path, "utf8")));
  } catch {
    return {};
  }
}
function writeJson(path: string, v: unknown): void {
  mkdirSync(join(path, ".."), { recursive: true, mode: 0o700 });
  const tmp = `${path}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(v, null, 2)}\n`, { mode: 0o600 });
  chmodSync(tmp, 0o600);
  renameSync(tmp, path);
}

export interface KeyRecord {
  backend: Backend;
  /** ISO date the key was stored. */
  at: string;
}

export interface KeyStoreOptions {
  dir: string;
  platform?: NodeJS.Platform;
  run?: Runner;
  env?: NodeJS.ProcessEnv;
  now?: () => Date;
}

export class KeyStore {
  readonly dir: string;
  private readonly platform: NodeJS.Platform;
  private readonly run: Runner;
  private readonly env: NodeJS.ProcessEnv;
  private readonly now: () => Date;

  constructor(o: KeyStoreOptions) {
    this.dir = o.dir;
    this.platform = o.platform ?? process.platform;
    this.run = o.run ?? realRunner;
    this.env = o.env ?? process.env;
    this.now = o.now ?? (() => new Date());
  }

  private get indexPath() {
    return join(this.dir, "eri-keys.json");
  }
  private get authPath() {
    return join(this.dir, "auth.json");
  }

  /** The secret store this machine has: the keychain, the Secret Service when the session has one, else the file. */
  async backend(): Promise<Backend> {
    if (this.platform === "darwin") return (await this.run("security", ["help"])).missing ? "file" : "keychain";
    if (this.platform === "linux" && !this.env.TERMUX_VERSION && !this.env.PREFIX?.includes("com.termux")) {
      if (!this.env.DBUS_SESSION_BUS_ADDRESS) return "file";
      // `search` on a name nobody has: exit 1 = a working store with nothing found; not found / no bus = unusable
      const r = await this.run("secret-tool", ["search", "service", `${SERVICE}-probe`, "account", "probe"]);
      return r.missing || r.code === null || r.code > 1 ? "file" : "secret-service";
    }
    return "file";
  }

  /** The providers that have a key, and where. No secret. */
  records(): Record<string, KeyRecord> {
    const out: Record<string, KeyRecord> = {};
    for (const [k, v] of Object.entries(readJson(this.indexPath))) {
      const r = obj(v);
      if (isKeyProvider(k) && (r.backend === "keychain" || r.backend === "secret-service" || r.backend === "file") && typeof r.at === "string") out[k] = { backend: r.backend, at: r.at };
    }
    return out;
  }

  /** Synchronous and touching no store: for `/model`'s «is there a key» question. The `auth.json` entry makes Pi see it too. */
  has(provider: string): boolean {
    return provider in this.records();
  }

  /** Stores `key` for `provider`; returns where, and whether the secret store failed and the file took it. Throws a message-less Error on a bad name or key (the caller checks first). */
  async set(provider: string, key: string, backend?: Backend): Promise<{ backend: Backend; fellBack: boolean }> {
    if (!isKeyProvider(provider) || !isValidKey(key)) throw new Error("invalid provider or key");
    const b = backend ?? (await this.backend());
    let where: Backend = b;
    if (b === "keychain") {
      // `security -i` reads its commands from stdin: the key is not in argv. -U replaces an existing item.
      // Its exit code says nothing about a refused command, so the item is looked up afterwards.
      await this.run("security", ["-i"], `add-generic-password -U -s ${SERVICE} -a ${provider} -l "ERI ${provider}" -w ${key}\n`);
      if (!(await this.exists("keychain", provider))) where = "file";
    } else if (b === "secret-service") {
      const r = await this.run("secret-tool", ["store", `--label=ERI ${provider}`, "service", SERVICE, "account", provider], key);
      if (r.code !== 0 || !(await this.exists("secret-service", provider))) where = "file";
    }
    const auth = readJson(this.authPath);
    auth[provider] = { type: "api_key", key: where === "file" ? key : `!${readCommand(where, provider)}` };
    writeJson(this.authPath, auth);
    writeJson(this.indexPath, { ...readJson(this.indexPath), [provider]: { backend: where, at: this.now().toISOString() } });
    return { backend: where, fellBack: where !== b };
  }

  /** Forgets the key of `provider` everywhere eri put it. True when there was one. */
  async remove(provider: string): Promise<boolean> {
    const rec = this.records()[provider];
    if (!rec) return false;
    if (rec.backend === "keychain") await this.run("security", ["delete-generic-password", "-s", SERVICE, "-a", provider]);
    else if (rec.backend === "secret-service") await this.run("secret-tool", ["clear", "service", SERVICE, "account", provider]);
    const auth = readJson(this.authPath);
    delete auth[provider];
    writeJson(this.authPath, auth);
    const idx = readJson(this.indexPath);
    delete idx[provider];
    writeJson(this.indexPath, idx);
    return true;
  }

  /**
   * Is the stored key really there? Asks the store for the item's existence WITHOUT its value (no `-w`). `file` entries are read from auth.json by presence only.
   */
  async verify(provider: string): Promise<"ok" | "missing" | "unavailable"> {
    const rec = this.records()[provider];
    if (!rec) return "missing";
    if (rec.backend === "file") return typeof obj(readJson(this.authPath)[provider]).key === "string" ? "ok" : "missing";
    return this.exists(rec.backend, provider, true);
  }

  private async exists(backend: Exclude<Backend, "file">, provider: string): Promise<boolean>;
  private async exists(backend: Exclude<Backend, "file">, provider: string, tri: true): Promise<"ok" | "missing" | "unavailable">;
  private async exists(backend: Exclude<Backend, "file">, provider: string, tri?: true): Promise<boolean | "ok" | "missing" | "unavailable"> {
    // the existence of the item only: no `-w`; secret-tool prints the match, which is only tested for being empty and dropped
    const r = backend === "keychain" ? await this.run("security", ["find-generic-password", "-s", SERVICE, "-a", provider]) : await this.run("secret-tool", ["search", "service", SERVICE, "account", provider]);
    const found = backend === "keychain" ? r.code === 0 : r.code === 0 && r.stdout.trim() !== "";
    if (!tri) return found;
    if (r.missing || r.code === null || (backend === "secret-service" && (r.code ?? 0) > 1)) return "unavailable";
    return found ? "ok" : "missing";
  }

  /** Whether `auth.json` is readable by others (a copy, a restore): the `file` backend is only as good as that. */
  authFileOpen(): boolean {
    try {
      return this.platform !== "win32" && existsSync(this.authPath) && (statSync(this.authPath).mode & 0o077) !== 0;
    } catch {
      return false;
    }
  }
}
