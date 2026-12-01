// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI's slash commands (plan §7.4) next to Pi's own (`/model`, `/resume`,
 * `/tree`, `/compact`…): `/whoami` and `/doctor`. They talk only to the
 * server the person logged in to, with the stored device token.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { VERSION as PI_VERSION } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { fetchBudget, spendText } from "./budget.ts";
import { fetchModels, isAdvisor, type EriEndpoint } from "./provider.ts";

export interface CommandOptions {
  lang: Lang;
  eriVersion: string;
  eriPiVersion: string;
  server?: string | null;
  endpoint?: EriEndpoint | null;
  /** Extra `/doctor` lines from the caller (the CLI: token file, config dir). */
  doctor?: () => string[];
  fetch?: typeof fetch;
}

const S = {
  it: {
    whoamiDesc: "Chi sei per il server ERI",
    doctorDesc: "Controlla versioni, server e credenziali",
    notLogged: "Non collegato a un server ERI: esegui `eri login`.",
    whoami: "{name} ({user}) su {server} · token «{token}»",
    unreachable: "Server non raggiungibile: {server} (VPN accesa?)",
    rejected: "Il server rifiuta il token: esegui di nuovo `eri login`.",
    models: "modelli: {n} ({ids})",
    advisors: "consulenti API: {ids}",
    spend: "spesa",
    ok: "ok",
  },
  en: {
    whoamiDesc: "Who you are for the ERI server",
    doctorDesc: "Check versions, server and credentials",
    notLogged: "Not connected to an ERI server: run `eri login`.",
    whoami: "{name} ({user}) on {server} · token «{token}»",
    unreachable: "Server unreachable: {server} (is the VPN on?)",
    rejected: "The server rejects the token: run `eri login` again.",
    models: "models: {n} ({ids})",
    advisors: "API advisors: {ids}",
    spend: "spend",
    ok: "ok",
  },
} as const;

const fill = (s: string, p: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (_, k: string) => String(p[k] ?? ""));

export async function whoami(o: CommandOptions): Promise<{ ok: boolean; text: string }> {
  const s = S[o.lang];
  if (!o.server || !o.endpoint) return { ok: false, text: s.notLogged };
  try {
    const res = await (o.fetch ?? fetch)(`${o.server}/v1/me`, {
      headers: { authorization: `Bearer ${o.endpoint.token}`, accept: "application/json" },
      signal: AbortSignal.timeout(8000),
      redirect: "error",
    });
    if (res.status === 401 || res.status === 403) return { ok: false, text: s.rejected };
    if (!res.ok) return { ok: false, text: fill(s.unreachable, { server: o.server }) };
    const me = (await res.json()) as { user_id?: string; display_name?: string; token_name?: string };
    return {
      ok: true,
      text: fill(s.whoami, {
        name: me.display_name || me.user_id || "?",
        user: me.user_id || "?",
        server: new URL(o.server).host,
        token: me.token_name || "?",
      }),
    };
  } catch {
    return { ok: false, text: fill(s.unreachable, { server: o.server }) };
  }
}

export async function doctor(o: CommandOptions): Promise<string[]> {
  const s = S[o.lang];
  const lines = [`eri ${o.eriVersion} · eri-pi ${o.eriPiVersion} · Pi ${PI_VERSION} · node ${process.version}`];
  if (o.endpoint) {
    const models = await fetchModels(o.endpoint, { fetch: o.fetch });
    if (models === "unauthorized") lines.push(`✗ ${s.rejected}`);
    else if (models === null || models === "not_found") lines.push(`✗ ${fill(s.unreachable, { server: o.server ?? o.endpoint.baseUrl })}`);
    else {
      lines.push(`✓ ${o.server ?? o.endpoint.baseUrl} · ${fill(s.models, { n: models.length, ids: models.map((m) => m.id).join(", ") })}`);
      const adv = models.filter(isAdvisor);
      if (adv.length) lines.push(`· ${fill(s.advisors, { ids: adv.map((m) => m.id).join(", ") })}`);
      const b = await fetchBudget(o.endpoint, { fetch: o.fetch });
      if (b.reachable && b.summary) lines.push(`${b.summary.limit > 0 && b.summary.used >= b.summary.limit ? "✗" : "✓"} ${s.spend}: ${spendText(b.summary, o.lang)}`);
    }
    if (o.server) {
      const me = await whoami(o);
      lines.push(`${me.ok ? "✓" : "✗"} ${me.text}`);
    }
  } else {
    lines.push(`✗ ${s.notLogged}`);
  }
  lines.push(...(o.doctor?.() ?? []));
  return lines;
}

export function installCommands(pi: ExtensionAPI, o: CommandOptions): void {
  const s = S[o.lang];
  pi.registerCommand("whoami", {
    description: s.whoamiDesc,
    handler: async (_args, ctx) => {
      const r = await whoami(o);
      ctx.ui.notify(r.text, r.ok ? "info" : "warning");
    },
  });
  pi.registerCommand("doctor", {
    description: s.doctorDesc,
    handler: async (_args, ctx) => {
      ctx.ui.notify((await doctor(o)).join("\n"), "info");
    },
  });
}
