// SPDX-License-Identifier: MPL-2.0
import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { isHeadless, isPiSubcommand, isPiUtility, mayChooseModel, parseEriArgs } from "../src/args.ts";
import { llmBase, parseInvite } from "../src/invite.ts";
import { compareVersions, npmInstallCommand, parseLatest, update, updateMessage } from "../src/update.ts";
import { createHash, generateKeyPairSync, sign } from "node:crypto";
import { prepareEnv } from "../src/env.ts";
import { login, logout, type Io } from "../src/login.ts";
import {
  agentDir,
  credentialsTooOpen,
  deleteToken,
  piHasDefaultProvider,
  readConfig,
  readToken,
  writeConfig,
  writeToken,
} from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-cli-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
let n = 0;
const freshDir = () => join(tmp, `agent-${++n}`);

describe("arguments", () => {
  it("passes Pi's arguments through and keeps eri's own", () => {
    assert.deepEqual(parseEriArgs(["-p", "ciao", "--color", "256", "--lang=it", "--model", "x"]), {
      command: "run",
      piArgs: ["-p", "ciao", "--model", "x"],
      color: "256",
      lang: "it",
    });
  });

  it("knows --version, login and logout, and leaves anything after -- alone", () => {
    assert.equal(parseEriArgs(["--version"]).command, "version");
    assert.equal(parseEriArgs(["-v"]).command, "version");
    assert.equal(parseEriArgs(["--", "-v"]).command, "run");
    assert.deepEqual(parseEriArgs(["--", "--color", "x"]).piArgs, ["--", "--color", "x"]);
    assert.equal(parseEriArgs(["logout"]).command, "logout");
    assert.deepEqual(parseEriArgs(["login", "--base-url", "https://x.example.test/v1", "--token-stdin", "--model=m"]).login, {
      baseUrl: "https://x.example.test/v1",
      model: "m",
      tokenStdin: true,
      verify: true,
    });
    assert.equal(parseEriArgs(["login", "--no-verify"]).login?.verify, false);
  });

  it("takes the server as a positional argument, and --pair", () => {
    const l = parseEriArgs(["login", "https://assist.example.test", "--pair", "sbpair_x"]).login!;
    assert.equal(l.server, "https://assist.example.test");
    assert.equal(l.pair, "sbpair_x");
    assert.match(parseEriArgs(["login", "a", "b"]).error!, /b/);
  });

  it("never accepts a token on the command line", () => {
    assert.equal(parseEriArgs(["login", "--token", "secret123"]).error, "--token");
  });

  it("rejects bad values of its own options", () => {
    assert.match(parseEriArgs(["--color", "rainbow"]).error!, /--color/);
    assert.match(parseEriArgs(["--lang", "fr"]).error!, /--lang/);
    assert.match(parseEriArgs(["login", "--base-url"]).error!, /--base-url/);
  });

  it("chooses the model only for a fresh session without an explicit choice", () => {
    assert.ok(mayChooseModel(["-p", "x"]));
    for (const a of [["--model", "m"], ["--provider=openai"], ["-c"], ["--resume"], ["--session", "f"], ["--models", "a,b"]]) {
      assert.ok(!mayChooseModel(a), a.join(" "));
    }
    assert.ok(mayChooseModel(["--", "--model"]));
  });

  it("Pi's package and config subcommands need no ERI login (scripts, dotfiles, CI)", () => {
    for (const a of [["mcp", "list"], ["install", "npm:x"], ["list"], ["config"], ["auth", "print-api-key"], ["--list-models"], ["--export", "f.jsonl"], ["--help"]]) {
      assert.ok(isPiUtility(a), a.join(" "));
    }
    assert.ok(isPiSubcommand(["mcp", "list"]) && !isPiSubcommand(["--theme", "x", "mcp"]) && !isPiSubcommand(["-p", "list"]));
    // a prompt that merely contains the word, or a real run, still needs the login
    for (const a of [["-p", "list the files"], ["fix the mcp config"], [], ["--", "--list-models"], ["-p", "x", "list"]]) {
      assert.ok(!isPiUtility(a), a.join(" "));
    }
  });

  it("works on Windows: no POSIX-mode warning, npm.cmd goes through the shell", () => {
    const dir = freshDir();
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, "eri-credentials.json"), "{}", { mode: 0o666 });
    chmodSync(join(dir, "eri-credentials.json"), 0o666);
    assert.ok(credentialsTooOpen(dir, "linux"));
    assert.ok(!credentialsTooOpen(dir, "win32"));
    assert.deepEqual(npmInstallCommand("/tmp/e.tgz", "linux"), { cmd: "npm", args: ["install", "-g", "--no-audit", "--no-fund", "/tmp/e.tgz"], shell: false });
    const w = npmInstallCommand("C:\\Users\\Jo Doe\\e.tgz", "win32");
    assert.equal(w.cmd, "npm.cmd");
    assert.ok(w.shell);
    assert.equal(w.args.at(-1), '"C:\\Users\\Jo Doe\\e.tgz"');
  });

  it("knows when there is no terminal UI", () => {
    assert.ok(isHeadless(["-p", "x"], true, true));
    assert.ok(isHeadless(["--mode", "json"], true, true));
    assert.ok(isHeadless(["--mode=rpc"], true, true));
    assert.ok(!isHeadless(["--mode", "interactive"], true, true));
    assert.ok(isHeadless([], false, true), "piped stdin = print mode");
    assert.ok(!isHeadless([], true, true));
  });
});

describe("invites", () => {
  const code = "sbpair_abcdefghijklmnop0123";
  it("reads the QR JSON, the brain:// URI, a bare code and a bare token", () => {
    assert.deepEqual(parseInvite(JSON.stringify({ v: 2, server: "https://a.example.test", pair: code, name: "x" })), {
      server: "https://a.example.test",
      code,
    });
    assert.deepEqual(parseInvite(`brain://add-profile?server=https%3A%2F%2Fa.example.test&pair=${code}&name=x`), {
      server: "https://a.example.test",
      code,
    });
    assert.deepEqual(parseInvite(`  ${code}\n`), { code });
    assert.deepEqual(parseInvite("sbmcp_abc123def456"), { token: "sbmcp_abc123def456" }); // gitleaks:allow (fake)
    assert.deepEqual(parseInvite('{"server":"https://a.example.test","token":"sbmcp_old_qr_123"}'), {
      server: "https://a.example.test",
      token: "sbmcp_old_qr_123",
    });
    assert.deepEqual(parseInvite("{not json"), {});
    assert.deepEqual(parseInvite(""), {});
  });

  it("puts the models under the server's /v1/code/llm/v1", () => {
    assert.equal(llmBase("https://a.example.test/"), "https://a.example.test/v1/code/llm/v1");
  });
});

describe("environment", () => {
  it("points Pi at eri's own directory and takes ERI_TOKEN out of the environment", () => {
    const env: NodeJS.ProcessEnv = {
      HOME: "/home/alice",
      ERI_TOKEN: " ecs1.a.b ",
      PI_CODING_AGENT_DIR: "/home/alice/.pi/agent",
      PI_CODING_AGENT_SESSION_DIR: "/somewhere",
      PI_TELEMETRY: "1",
    };
    assert.deepEqual(prepareEnv(env), { envToken: "ecs1.a.b" });
    assert.equal(env.ERI_TOKEN, undefined);
    assert.equal(env.PI_CODING_AGENT_DIR, "/home/alice/.eri/agent");
    assert.equal(env.PI_CODING_AGENT_SESSION_DIR, undefined);
    assert.equal(env.PI_TELEMETRY, "0");
    assert.equal(env.PI_SKIP_VERSION_CHECK, "1");
  });

  it("honours ERI_CODING_AGENT_DIR and ERI_CODING_AGENT_SESSION_DIR", () => {
    const env: NodeJS.ProcessEnv = { ERI_CODING_AGENT_DIR: "/x/agent", ERI_CODING_AGENT_SESSION_DIR: "/x/s" };
    assert.deepEqual(prepareEnv(env), { envToken: null });
    assert.equal(env.PI_CODING_AGENT_DIR, "/x/agent");
    assert.equal(env.PI_CODING_AGENT_SESSION_DIR, "/x/s");
    assert.equal(agentDir({ HOME: "/home/bob" }), "/home/bob/.eri/agent");
  });
});

describe("store", () => {
  it("keeps the token in a 0600 file inside a 0700 directory", () => {
    const dir = freshDir();
    writeToken(dir, "ecs1.secret.value");
    assert.equal(readToken(dir), "ecs1.secret.value");
    assert.equal(statSync(join(dir, "eri-credentials.json")).mode & 0o777, 0o600);
    assert.equal(statSync(dir).mode & 0o777, 0o700);
    assert.ok(!credentialsTooOpen(dir));
    assert.ok(deleteToken(dir));
    assert.equal(readToken(dir), null);
    assert.ok(!deleteToken(dir));
  });

  it("notices a credentials file others can read", async () => {
    const dir = freshDir();
    writeToken(dir, "ecs1.secret.value");
    (await import("node:fs")).chmodSync(join(dir, "eri-credentials.json"), 0o644);
    assert.ok(credentialsTooOpen(dir));
  });

  it("keeps the non-secret config apart, and reads Pi's default provider", () => {
    const dir = freshDir();
    assert.deepEqual(readConfig(dir), {});
    writeConfig(dir, { baseUrl: "https://x.example.test/v1", model: "eri-high" });
    assert.deepEqual(readConfig(dir), { baseUrl: "https://x.example.test/v1", model: "eri-high" });
    assert.ok(!readFileSync(join(dir, "eri.json"), "utf8").includes("token"));
    assert.ok(!piHasDefaultProvider(dir));
    writeFileSync(join(dir, "settings.json"), JSON.stringify({ defaultProvider: "anthropic" }));
    assert.ok(piHasDefaultProvider(dir));
  });
});

// ── login ────────────────────────────────────────────────────────────────────

function io(stdinText: string, fetchImpl: typeof fetch, env: NodeJS.ProcessEnv = {}) {
  const stdin = new PassThrough() as unknown as NodeJS.ReadStream;
  (stdin as unknown as PassThrough).end(stdinText);
  let out = "";
  let err = "";
  const sink = (f: (s: string) => void) => ({ write: (s: string) => (f(s), true) }) as unknown as NodeJS.WriteStream;
  const x: Io = { stdin, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env, fetch: fetchImpl };
  return { io: x, out: () => out, err: () => err };
}

const okFetch = (async () => Response.json({ data: [{ id: "eri-tastiera" }, { id: "eri-high" }] })) as typeof fetch;
const TOKEN = "ecs1.eyJzaWQiOiJ4In0.c2lnbmF0dXJl"; // gitleaks:allow (a fake token for the test)

describe("eri login to a server", () => {
  const CODE = "sbpair_abcdefghijklmnop0123";
  function serverFetch(opts: { models?: number; pair?: number } = {}) {
    const calls: string[] = [];
    const f = (async (url: string | URL, init?: RequestInit) => {
      const u = String(url);
      calls.push(`${init?.method ?? "GET"} ${u}`);
      if (u.endsWith("/v1/app/pair")) {
        if ((opts.pair ?? 200) !== 200) return new Response("{}", { status: opts.pair });
        assert.deepEqual(JSON.parse(String(init?.body)), { code: CODE });
        return Response.json({ token: TOKEN, name: "app-alice-cli" });
      }
      if ((opts.models ?? 200) !== 200) return new Response("{}", { status: opts.models });
      assert.equal((init?.headers as Record<string, string>).authorization, `Bearer ${TOKEN}`);
      return Response.json({ data: [{ id: "eri-high", context_window: 65536 }] });
    }) as typeof fetch;
    return { f, calls };
  }

  it("exchanges the pairing code once and keeps the device token", async () => {
    const dir = freshDir();
    const { f, calls } = serverFetch();
    const t = io(CODE, f);
    assert.equal(await login({ server: "https://assist.example.test", tokenStdin: true, verify: true }, dir, "en", t.io), 0);
    assert.deepEqual(calls, [
      "POST https://assist.example.test/v1/app/pair",
      "GET https://assist.example.test/v1/code/llm/v1/models",
    ]);
    assert.equal(readToken(dir), TOKEN);
    assert.deepEqual(readConfig(dir), {
      server: "https://assist.example.test",
      baseUrl: "https://assist.example.test/v1/code/llm/v1",
      model: "eri-high",
    });
    assert.ok(!t.out().includes(TOKEN));
  });

  it("takes the server from the QR when none is given", async () => {
    const dir = freshDir();
    const qr = `brain://add-profile?server=https%3A%2F%2Fassist.example.test&pair=${CODE}`;
    assert.equal(await login({ pair: qr, tokenStdin: true, verify: true }, dir, "en", io("", serverFetch().f).io), 0);
    assert.equal(readConfig(dir).server, "https://assist.example.test");
  });

  it("explains a used code, a token not enabled for ERI Code, and local sessions off", async () => {
    const run = async (o: { models?: number; pair?: number }, stdin: string) => {
      const t = io(stdin, serverFetch(o).f);
      const code = await login({ server: "https://assist.example.test", tokenStdin: true, verify: true }, freshDir(), "en", t.io);
      return { code, err: t.err() };
    };
    let r = await run({ pair: 404 }, CODE);
    assert.equal(r.code, 4);
    assert.match(r.err, /already used or expired/);
    r = await run({ models: 403 }, TOKEN);
    assert.equal(r.code, 4);
    assert.match(r.err, /does not enable ERI Code/);
    r = await run({ models: 404 }, TOKEN);
    assert.equal(r.code, 1);
    assert.match(r.err, /CODE_LOCAL_LLM=1/);
  });

  it("refuses plain http to a public server", async () => {
    const t = io(TOKEN, serverFetch().f);
    assert.equal(await login({ server: "http://assist.example.test", tokenStdin: true, verify: true }, freshDir(), "en", t.io), 1);
  });
});

describe("eri login", () => {
  it("stores the token once the server accepts it, and never prints it", async () => {
    const dir = freshDir();
    const t = io(`${TOKEN}\n`, okFetch);
    const code = await login({ baseUrl: "https://llm.example.test/v1/", model: "eri-high", tokenStdin: true, verify: true }, dir, "en", t.io);
    assert.equal(code, 0);
    assert.equal(readToken(dir), TOKEN);
    assert.deepEqual(readConfig(dir), { baseUrl: "https://llm.example.test/v1", model: "eri-high" });
    assert.match(t.out(), /Connected to llm\.example\.test: 2 models, starting with eri-high\./);
    assert.ok(!t.out().includes(TOKEN) && !t.err().includes(TOKEN));
  });

  it("does not store a token the server rejects (exit 4)", async () => {
    const dir = freshDir();
    const t = io(TOKEN, (async () => new Response("{}", { status: 401 })) as typeof fetch);
    assert.equal(await login({ baseUrl: "https://llm.example.test/v1", tokenStdin: true, verify: true }, dir, "it", t.io), 4);
    assert.equal(readToken(dir), null);
    assert.match(t.err(), /rifiuta il token/);
  });

  it("does not store anything when the server is unreachable, unless --no-verify", async () => {
    const down = (async () => {
      throw new TypeError("fetch failed");
    }) as typeof fetch;
    const dir = freshDir();
    assert.equal(await login({ baseUrl: "https://llm.example.test/v1", tokenStdin: true, verify: true }, dir, "en", io(TOKEN, down).io), 1);
    assert.equal(readToken(dir), null);
    const t = io(TOKEN, down);
    assert.equal(await login({ baseUrl: "https://llm.example.test/v1", tokenStdin: true, verify: false }, dir, "en", t.io), 0);
    assert.equal(readToken(dir), TOKEN);
    assert.match(t.out(), /not verified/);
  });

  it("refuses malformed tokens, missing URLs and plain http to a public host", async () => {
    const dir = freshDir();
    assert.equal(await login({ baseUrl: "https://llm.example.test/v1", tokenStdin: true, verify: true }, dir, "en", io("$HOME_X_Y", okFetch).io), 4);
    assert.equal(await login({ baseUrl: "https://llm.example.test/v1", tokenStdin: true, verify: true }, dir, "en", io("", okFetch).io), 4);
    assert.equal(await login({ tokenStdin: true, verify: true }, dir, "en", io(TOKEN, okFetch).io), 1);
    assert.equal(await login({ baseUrl: "http://llm.example.test/v1", tokenStdin: true, verify: true }, dir, "en", io(TOKEN, okFetch).io), 1);
    assert.equal(readToken(dir), null);
  });

  it("takes the server from ERI_SERVER, and logout forgets the token", async () => {
    const dir = freshDir();
    const t = io(TOKEN, okFetch, { ERI_SERVER: "https://assist.example.test" });
    assert.equal(await login({ tokenStdin: true, verify: true }, dir, "en", t.io), 0);
    assert.equal(readConfig(dir).baseUrl, "https://assist.example.test/v1/code/llm/v1");
    assert.equal(readConfig(dir).model, "eri-tastiera");
    const out = io("", okFetch);
    await logout(dir, "en", out.io);
    assert.equal(readToken(dir), null);
    assert.match(out.out(), /Token removed/);
  });
});

describe("eri update", () => {
  const tgz = Buffer.from("fake tarball");
  const sha = createHash("sha256").update(tgz).digest("hex");
  const server = (latest: unknown, body: Buffer = tgz) =>
    (async (url: string | URL) => {
      const u = String(url);
      if (u.endsWith("/latest.json")) return Response.json(latest);
      if (u.endsWith(".tgz")) return new Response(body);
      return new Response("", { status: 404 });
    }) as typeof fetch;
  // `eri update` refuses an unsigned release: sign every latest.json these tests serve with a throwaway key.
  const kp = generateKeyPairSync("ed25519");
  const trusted = { ERI_UPDATE_PUBKEY: kp.publicKey.export({ type: "spki", format: "pem" }).toString() };
  const signed = (l: { version: string; tarball: string; sha256: string }) => ({ ...l, sig: sign(null, Buffer.from(updateMessage(l)), kp.privateKey).toString("base64") });
  const run = async (latest: { version: string; tarball: string; sha256: string }, check = false, body?: Buffer) => {
    const lines: string[] = [];
    const installed: string[] = [];
    const code = await update(
      { lang: "en", current: "0.1.0", server: "https://a.example.test", env: trusted, check, fetch: server(signed(latest), body) },
      (s) => lines.push(s),
      (s) => lines.push(`ERR ${s}`),
      (file) => (installed.push(file), 0),
    );
    return { code, lines, installed };
  };

  it("compares versions like semver", () => {
    assert.equal(compareVersions("0.2.0", "0.1.9"), 1);
    assert.equal(compareVersions("0.1.0", "0.1.0"), 0);
    assert.equal(compareVersions("0.6.0-rc.10", "0.6.0-rc.9"), 1);
    assert.equal(compareVersions("0.6.0-rc.1", "0.6.0"), -1);
    assert.equal(compareVersions("0.6.0-rc.1-x", "0.6.0-rc.1"), 1);
    assert.equal(compareVersions("0.6.0-rc", "0.6.0-rc.1"), -1);
    assert.equal(compareVersions("0.1.0-rc.1", "0.1.0"), -1);
    assert.equal(compareVersions("1.0.0", "0.99.99"), 1);
  });

  it("installs a newer release after checking its sha256", async () => {
    const r = await run({ version: "0.2.0", tarball: "enricof64-eri-0.2.0.tgz", sha256: sha });
    assert.equal(r.code, 0);
    assert.equal(r.installed.length, 1);
    assert.match(r.installed[0], /enricof64-eri-0\.2\.0\.tgz$/);
    assert.deepEqual(r.lines.slice(-1), ["eri 0.2.0 installed."]);
  });

  it("from 0.2.0 offers 0.3.0 (a latest.json like the server's), installs it, and has nothing for 0.3.0", async () => {
    const latest = { version: "0.3.0", tarball: "enricof64-eri-0.3.0.tgz", sha256: sha, pi: "1.3.0" };
    const go = async (current: string, check: boolean) => {
      const lines: string[] = [];
      const installed: string[] = [];
      const code = await update({ lang: "en", current, server: "https://a.example.test", env: trusted, check, fetch: server(signed(latest)) }, (s) => lines.push(s), (s) => lines.push(`ERR ${s}`), (f) => (installed.push(f), 0));
      return { code, lines, installed };
    };
    const c = await go("0.2.0", true);
    assert.deepEqual(c.lines, ["eri 0.3.0 is available (you have 0.2.0)."]);
    const i = await go("0.2.0", false);
    assert.deepEqual(i.lines.slice(-1), ["eri 0.3.0 installed."]);
    assert.match(i.installed[0], /enricof64-eri-0\.3\.0\.tgz$/);
    assert.deepEqual((await go("0.3.0", false)).lines, ["eri 0.3.0 is the latest version."]);
  });

  it("refuses a tarball that does not match, and only reports with --check", async () => {
    assert.equal((await run({ version: "0.2.0", tarball: "x.tgz", sha256: sha }, false, Buffer.from("evil"))).installed.length, 0);
    const c = await run({ version: "0.2.0", tarball: "x.tgz", sha256: sha }, true);
    assert.equal(c.installed.length, 0);
    assert.match(c.lines[0], /0\.2\.0 is available/);
    assert.match((await run({ version: "0.1.0", tarball: "x.tgz", sha256: sha })).lines[0], /latest version/);
    assert.equal(parseLatest({ version: "1.0.0", tarball: "../../etc/passwd.tgz", sha256: sha }), null);
  });
});

// ── sign-in with the server's identity provider (SPEC §94.6) ─────────────────
describe("eri login with the server's provider", () => {
  const SERVER = "https://assist.example.test";
  const IDP = "https://auth.example.test";
  const DEVICE_TOKEN = "sbmcp_0123456789abcdef0123456789abcdef0123456789abcdef"; // gitleaks:allow (fake)

  function world(opts: { providers?: unknown; exchange?: number; poll?: string[] } = {}) {
    const calls: string[] = [];
    const bodies: Record<string, string> = {};
    const polls = [...(opts.poll ?? ["authorization_pending"])];
    const f = (async (url: string | URL, init?: RequestInit) => {
      const u = String(url);
      calls.push(`${init?.method ?? "GET"} ${u}`);
      bodies[u] = String(init?.body ?? "");
      if (u === `${SERVER}/v1/auth/providers`) {
        return Response.json(
          opts.providers ?? {
            default: "pocket-id",
            providers: [{ id: "pocket-id", name: "Pocket ID", type: "oidc", issuer: IDP, client_id: "eri-apps", flows: ["device", "pkce"] }],
          },
        );
      }
      if (u === `${IDP}/.well-known/openid-configuration`) {
        return Response.json({ issuer: IDP, device_authorization_endpoint: `${IDP}/device`, token_endpoint: `${IDP}/token` });
      }
      if (u === `${IDP}/device`) {
        return Response.json({ device_code: "dc", user_code: "WXYZ-1234", verification_uri: `${IDP}/device`, interval: 5, expires_in: 300 });
      }
      if (u === `${IDP}/token`) {
        const e = polls.shift();
        if (e) return Response.json({ error: e }, { status: 400 });
        return Response.json({ id_token: "header.payload.sig" });
      }
      if (u === `${SERVER}/v1/auth/exchange`) {
        if ((opts.exchange ?? 200) !== 200) {
          return Response.json({ error: { code: "auth.identity_unknown", message: "x" } }, { status: opts.exchange });
        }
        return Response.json({ token: DEVICE_TOKEN, name: "app-alice-eri-cli-mac", user_id: "alice" });
      }
      if (u === `${SERVER}/v1/auth/logout`) return Response.json({ revoked: "app-alice-eri-cli-mac" });
      if (u.endsWith("/models")) return Response.json({ data: [{ id: "eri-high" }] });
      return new Response("{}", { status: 404 });
    }) as typeof fetch;
    return { f, calls, bodies };
  }

  function tio(stdinText: string, f: typeof fetch, tty: boolean, env: NodeJS.ProcessEnv = {}) {
    const t = io(stdinText, f, { ERI_DEVICE_NAME: "mac", ...env });
    (t.io.stdin as { isTTY?: boolean }).isTTY = tty;
    t.io.sleep = async () => {};
    const opened: string[] = [];
    t.io.openUrl = (u) => void opened.push(u);
    return { ...t, opened };
  }

  it("--provider: device code on screen, id_token exchanged once, device token stored and never printed", async () => {
    const dir = freshDir();
    const w = world();
    const t = tio("", w.f, false);
    assert.equal(await login({ server: SERVER, provider: "pocket-id", tokenStdin: false, verify: true }, dir, "en", t.io), 0, t.err());
    assert.deepEqual(w.calls, [
      `GET ${SERVER}/v1/auth/providers`,
      `GET ${IDP}/.well-known/openid-configuration`,
      `POST ${IDP}/device`,
      `POST ${IDP}/token`,
      `POST ${IDP}/token`,
      `POST ${SERVER}/v1/auth/exchange`,
      `GET ${SERVER}/v1/code/llm/v1/models`,
    ]);
    assert.deepEqual(JSON.parse(w.bodies[`${SERVER}/v1/auth/exchange`]), {
      provider: "pocket-id",
      id_token: "header.payload.sig",
      device: { kind: "cli", name: "mac", app: "cli" },
    });
    assert.equal(readToken(dir), DEVICE_TOKEN);
    assert.equal(readConfig(dir).server, SERVER);
    assert.match(t.out(), /Open https:\/\/auth\.example\.test\/device and sign in with Pocket ID/);
    assert.match(t.out(), /WXYZ-1234/);
    assert.match(t.out(), /«app-alice-eri-cli-mac»/);
    assert.deepEqual(t.opened, [`${IDP}/device`]);
    for (const s of [DEVICE_TOKEN, "header.payload.sig"]) assert.ok(!t.out().includes(s) && !t.err().includes(s));
  });

  it("interactive: «Sign in with Pocket ID» is the default choice", async () => {
    const dir = freshDir();
    const t = tio("\r", world().f, true);
    assert.equal(await login({ server: SERVER, tokenStdin: false, verify: true }, dir, "en", t.io), 0, t.err());
    assert.match(t.out(), /1\) Sign in with Pocket ID/);
    assert.match(t.out(), /2\) Paste/);
    assert.equal(readToken(dir), DEVICE_TOKEN);
  });

  it("an identity the server does not know: exit 4, nothing stored", async () => {
    const dir = freshDir();
    const t = tio("", world({ exchange: 403 }).f, false);
    assert.equal(await login({ server: SERVER, provider: "pocket-id", tokenStdin: false, verify: true }, dir, "en", t.io), 4);
    assert.match(t.err(), /not linked to any ERI user/);
    assert.equal(readToken(dir), null);
  });

  it("denied and expired at the provider: exit 4", async () => {
    for (const [e, rx] of [
      ["access_denied", /denied/],
      ["expired_token", /expired/],
    ] as const) {
      const t = tio("", world({ poll: [e] }).f, false);
      assert.equal(await login({ server: SERVER, provider: "pocket-id", tokenStdin: false, verify: true }, freshDir(), "en", t.io), 4);
      assert.match(t.err(), rx);
    }
  });

  it("an unknown --provider, or --provider with a pasted code, is a usage error", async () => {
    let t = tio("", world().f, false);
    assert.equal(await login({ server: SERVER, provider: "google", tokenStdin: false, verify: true }, freshDir(), "en", t.io), 1);
    assert.match(t.err(), /available: pocket-id/);
    t = tio("", world().f, false);
    assert.equal(await login({ server: SERVER, provider: "pocket-id", tokenStdin: true, verify: true }, freshDir(), "en", t.io), 1);
  });

  it("a server without providers keeps the old prompt", async () => {
    const dir = freshDir();
    const w = world({ providers: { providers: [] } });
    const t = tio(`${TOKEN}\r`, w.f, true);
    assert.equal(await login({ server: SERVER, tokenStdin: false, verify: true }, dir, "en", t.io), 0, t.err());
    assert.ok(!/Sign in with/.test(t.out()));
    assert.match(t.out(), /Paste the «Link the app» QR text/);
    assert.equal(readToken(dir), TOKEN);
    assert.deepEqual(w.calls, [`GET ${SERVER}/v1/auth/providers`, `GET ${SERVER}/v1/code/llm/v1/models`]);
  });

  it("--no-provider never asks the server for providers", async () => {
    const w = world();
    const t = tio(`${TOKEN}\r`, w.f, true);
    assert.equal(await login({ server: SERVER, noProvider: true, tokenStdin: false, verify: true }, freshDir(), "en", t.io), 0, t.err());
    assert.ok(!w.calls.some((c) => c.includes("/v1/auth/")));
  });

  it("an unreachable server stops the login with its address and code, never a silent paste; the macOS hint only on darwin", async () => {
    const down = (async () => {
      throw Object.assign(new TypeError("fetch failed"), { cause: { code: "EHOSTUNREACH" } });
    }) as typeof fetch;
    const dir = freshDir();
    const mac = tio("", down, true);
    mac.io.platform = "darwin";
    assert.equal(await login({ server: SERVER, tokenStdin: false, verify: true }, dir, "en", mac.io), 1);
    assert.match(mac.err(), /https:\/\/assist\.example\.test\/v1\/auth\/providers/);
    assert.match(mac.err(), /EHOSTUNREACH/);
    assert.match(mac.err(), /«Local Network»/);
    assert.ok(!/Paste the «Link the app» QR text/.test(mac.out()));
    assert.equal(readToken(dir), null);

    const linux = tio("", down, true);
    linux.io.platform = "linux";
    assert.equal(await login({ server: SERVER, tokenStdin: false, verify: true }, freshDir(), "en", linux.io), 1);
    assert.match(linux.err(), /EHOSTUNREACH/);
    assert.ok(!/Local Network/.test(linux.err()));
    assert.ok(!/Paste the «Link the app» QR text/.test(linux.out()));
  });

  it("logout revokes the token on the server, then forgets it; unreachable still forgets", async () => {
    let dir = freshDir();
    writeToken(dir, DEVICE_TOKEN);
    writeConfig(dir, { server: SERVER, baseUrl: `${SERVER}/v1/code/llm/v1` });
    const w = world();
    const t = tio("", w.f, false);
    assert.equal(await logout(dir, "en", t.io), 0);
    assert.deepEqual(w.calls, [`POST ${SERVER}/v1/auth/logout`]);
    assert.match(t.out(), /Token revoked on assist\.example\.test\.\nToken removed\./);
    assert.equal(readToken(dir), null);

    dir = freshDir();
    writeToken(dir, DEVICE_TOKEN);
    writeConfig(dir, { server: SERVER });
    const down = (async () => {
      throw new TypeError("fetch failed");
    }) as typeof fetch;
    const t2 = tio("", down, false);
    assert.equal(await logout(dir, "en", t2.io), 0);
    assert.match(t2.out(), /Cannot revoke the token on assist\.example\.test/);
    assert.equal(readToken(dir), null);
  });

  it("parses --provider and --no-provider", () => {
    assert.equal(parseEriArgs(["login", "--provider", "pocket-id"]).login?.provider, "pocket-id");
    assert.equal(parseEriArgs(["login", "--provider=kc"]).login?.provider, "kc");
    assert.equal(parseEriArgs(["login", "--no-provider"]).login?.noProvider, true);
    assert.match(parseEriArgs(["login", "--provider"]).error!, /--provider/);
  });
});
