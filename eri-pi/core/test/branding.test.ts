// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Internal ticket #48: `eri` is Pi (earendil-works/pi, MIT) with the ERI
 * layer on top, but the product a person sees must say ERI, not Pi — except
 * where the licence earns Pi a credit, which stays in `eri --version` and
 * `/doctor` (cli/src/run.ts, core/src/commands.ts), never in surfaces a
 * person sees on every session: the splash header, the `eri` provider's own
 * `/login` name, and `/whoami` and `/doctor`'s own description and output
 * text (their one "Pi" is the diagnostic version line, covered by the
 * allowlist, not by the description or the rest of the output).
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createEriExtension } from "../src/index.ts";
import { doctor, whoami } from "../src/commands.ts";
import { factLines } from "../src/header.ts";
import { t, type Lang, type StringKey } from "../src/i18n.ts";

type Handler = (event: unknown, ctx: unknown) => unknown;

function fakePi() {
  const commands = new Map<string, { description?: string; handler: (args: string, ctx: unknown) => Promise<void> }>();
  const providers: [string, { name?: string; oauth?: { name: string } }][] = [];
  const api = {
    registerShortcut() {},
    registerTool() {},
    registerCommand(name: string, c: { description?: string; handler: (args: string, ctx: unknown) => Promise<void> }) {
      commands.set(name, c);
    },
    on(_name: string, _h: Handler) {
      return () => {};
    },
    registerProvider(name: string, config: { name?: string; oauth?: { name: string } }) {
      providers.push([name, config]);
    },
  };
  return { api, commands, providers };
}

/** Surfaces where "Pi" is the licence credit, not branding (internal ticket #48). */
const ALLOWED_PI_SURFACES = new Set(["doctor() diagnostic line"]);

function assertNoPi(label: string, text: string): void {
  assert.ok(!ALLOWED_PI_SURFACES.has(label) && /\bPi\b/.test(text) === false, `"${label}" names Pi where it should name ERI: ${JSON.stringify(text)}`);
}

describe("branding: ERI, not Pi, outside the licence credit (internal ticket #48)", () => {
  it("the eri provider's own /login name is «ERI», never a Pi-style provider label", () => {
    const pi = fakePi();
    createEriExtension({ oauth: { name: "ERI", login: async () => ({ refresh: "", access: "", expires: 0 }), refreshToken: async (c) => c, getApiKey: () => "" } })(
      pi.api as never,
    );
    assert.equal(pi.providers.length, 1);
    const [, config] = pi.providers[0];
    assert.equal(config.oauth?.name, "ERI");
    assertNoPi("registered provider display name", config.name ?? "");
  });

  it("/whoami and /doctor describe themselves without mentioning Pi", () => {
    const pi = fakePi();
    createEriExtension({})(pi.api as never);
    for (const [name, c] of pi.commands) {
      assertNoPi(`/${name} description`, c.description ?? "");
    }
  });

  it("/whoami's own output never mentions Pi, logged in or not", async () => {
    assertNoPi("whoami(): not logged in", (await whoami({ lang: "en", eriVersion: "0.2.0", eriPiVersion: "0.2.0" })).text);
    const r = await whoami({
      lang: "en",
      eriVersion: "0.2.0",
      eriPiVersion: "0.2.0",
      server: "https://assist.example.test",
      endpoint: { baseUrl: "https://assist.example.test/v1", token: "t" },
      fetch: (async () => Response.json({ user_id: "alice", display_name: "Alice", token_name: "cli" })) as typeof fetch,
    });
    assertNoPi("whoami(): logged in", r.text);
  });

  it("/doctor's version line is the one allowed Pi mention; every other line is Pi-free", async () => {
    const lines = await doctor({ lang: "en", eriVersion: "0.2.0", eriPiVersion: "0.2.0", doctor: () => ["config: ~/.eri/agent"] });
    assert.match(lines[0], /\bPi\b/, "the version line is the documented licence-credit exception");
    for (const line of lines.slice(1)) assertNoPi("doctor() line", line);
  });

  it("the splash header a person sees every session names only ERI", () => {
    for (const lang of ["it", "en"] as Lang[]) {
      const lines = factLines({ eriVersion: "9.9.9", piVersion: "1.3.0", project: "shop", model: "eri-high", cwd: "~/src/shop" }, lang);
      assertNoPi("header splash", lines.join("\n"));
    }
  });

  it("every i18n string (the header's labels) is Pi-free", () => {
    const keys: StringKey[] = ["hello", "project", "model", "access", "local", "noModel", "hints"];
    for (const lang of ["it", "en"] as Lang[]) for (const key of keys) assertNoPi(`i18n ${lang}.${key}`, t(lang, key));
  });
});
