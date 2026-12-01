// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri remote enable|disable|status` (SPEC §580): the per-machine switch for remote control of this terminal's
 * sessions from the web. Off by default. `enable` is refused without a terminal and with `ERI_TOKEN` from the
 * environment, and always asks the person to type a confirmation: there is no `--yes`.
 */
import { registerCommand } from "./registry.ts";
import { createInterface } from "node:readline/promises";
import { RemoteClient, fingerprintOf, pinKey, readPinned, readRemoteLog, readRemoteState, readSyncState, remoteApprovalsOn, unpinKey, validPublicKey, writeRemoteState, type Lang } from "@enricof64/eri-pi";
import { EXIT_AUTH, EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import { readConfig, readToken } from "./store.ts";

const T = {
  it: {
    usage: "uso: eri remote enable|disable|status|log|pair CHIAVE|unpair",
    logNone: "Nessun comando remoto registrato su questa macchina.",
    logHead: "Ultimi comandi arrivati da telefono/web (tempo · sessione · comando · decisione · esito):",
    pairUsage: "uso: eri remote pair CHIAVE_PUBBLICA_BASE64 (la chiave che l'app mostra, 32 byte Ed25519)",
    pairShow: "Chiave del telefono. Impronta:\n  {fp}\nConfrontala CON QUELLA MOSTRATA SULL'APP (non su questo schermo soltanto).",
    pairAsk: "Le impronte coincidono? Scrivi «sì»: ",
    paired: "Chiave fissata. Con ERI_REMOTE_APPROVALS=1 un comando da web parte solo con la tua approvazione firmata dal telefono.",
    pairedOff: "Chiave fissata, ma le approvazioni remote sono SPENTE: servono anche ERI_REMOTE_APPROVALS=1 nell'ambiente. Finché non ci sono, un turno remoto resta in sola lettura.",
    unpaired: "Chiave del telefono rimossa: i turni remoti tornano in sola lettura.",
    pinned: "Approvazioni dal telefono: chiave {fp} ({on})",
    notPinned: "Approvazioni firmate (modalità §677): nessuna chiave fissata. Le richieste normali arrivano comunque sul telefono (SPEC §771).",
    approvalsOn: "attive",
    approvalsOff: "spente: manca ERI_REMOTE_APPROVALS=1",
    needLogin: "Non collegato: esegui `eri login`.",
    notty: "Il controllo remoto si attiva solo da un terminale, a mano (non con -p, in pipe o con ERI_TOKEN da ambiente).",
    nosync: "Il controllo remoto richiede il mirror delle sessioni: `eri sync enable`.",
    srvOff: "Questo server non abilita il controllo remoto (CODE_CLI_REMOTE).",
    revoked: "Questa macchina e' stata revocata dal web: riammettila da ERI Code e riprova.",
    fail: "Non riesco a contattare il server (VPN?): riprova.",
    notice:
      "Controllo remoto di QUESTA macchina da ERI Chat e dal web:\n" +
      "  - la connessione e' in uscita verso il tuo server (dietro VPN); non si apre nessuna porta;\n" +
      "  - solo i tuoi dispositivi (login Pocket ID o app dello stesso utente) vedono la sessione e possono scrivere,\n" +
      "    interrompere, cambiare i permessi e rispondere alle richieste di approvazione;\n" +
      "  - un messaggio avvia un turno con i permessi della sessione (Plan = sola lettura; Full-auto dal telefono solo con conferma);\n" +
      "  - le richieste arrivano qui e sul telefono: vale la prima risposta, 45 s senza risposta = no;\n" +
      "  - la VPN non protegge da un errore del modello o da un testo ostile letto da un file: per questo le approvazioni restano;\n" +
      "  - ogni comando e' registrato qui (`eri remote log`) e sul server (senza contenuto);\n" +
      "  - spegni con `eri remote disable`, o da ERI Chat/web con «Scollega».",
    ask: "Scrivi «si» per attivare: ",
    yes: ["si", "sì", "yes", "y", "s"],
    aborted: "Non attivato.",
    done: "Controllo remoto ATTIVO per questa macchina (`eri remote disable` per spegnerlo, `eri remote log` per vedere cosa e' arrivato). Vale per le sessioni eri in un terminale.",
    off: "Controllo remoto: spento (`eri remote enable`).",
    on: "Controllo remoto: ATTIVO su questa macchina (id {id}).",
    server: "Server: {x}",
    srvOn: "abilitato",
    srvUnknown: "irraggiungibile",
    syncOff: "Attenzione: il mirror delle sessioni e' spento, quindi da remoto non si vede nulla.",
    disabled: "Controllo remoto spento.",
  },
  en: {
    usage: "usage: eri remote enable|disable|status|log|pair KEY|unpair",
    logNone: "No remote command logged on this machine.",
    logHead: "Last commands from the phone/web (time · session · command · decision · result):",
    pairUsage: "usage: eri remote pair PUBLIC_KEY_BASE64 (the key the app shows, 32-byte Ed25519)",
    pairShow: "The phone's key. Fingerprint:\n  {fp}\nCompare it WITH THE ONE THE APP SHOWS (not only on this screen).",
    pairAsk: "Do the fingerprints match? Type «yes»: ",
    paired: "Key pinned. With ERI_REMOTE_APPROVALS=1 a command from the web runs only with your approval signed by the phone.",
    pairedOff: "Key pinned, but remote approvals are OFF: they also need ERI_REMOTE_APPROVALS=1 in the environment. Until then a remote turn stays read-only.",
    unpaired: "Phone key removed: remote turns are read-only again.",
    pinned: "Approvals from the phone: key {fp} ({on})",
    notPinned: "Signed approvals (the §677 mode): no key pinned. Ordinary requests still reach the phone (SPEC §771).",
    approvalsOn: "on",
    approvalsOff: "off: ERI_REMOTE_APPROVALS=1 is missing",
    needLogin: "Not logged in: run `eri login`.",
    notty: "Remote control can only be turned on by hand, from a terminal (not with -p, piped, or with ERI_TOKEN from the environment).",
    nosync: "Remote control needs the session mirror: `eri sync enable`.",
    srvOff: "This server does not enable remote control (CODE_CLI_REMOTE).",
    revoked: "This machine was revoked from the web: allow it again in ERI Code, then retry.",
    fail: "Cannot reach the server (VPN?): try again.",
    notice:
      "Remote control of THIS machine from ERI Chat and the web:\n" +
      "  - the connection is outbound to your own server (behind the VPN); no port is opened;\n" +
      "  - only your own devices (Pocket ID sign-in, or an app of the same user) see the session and may write,\n" +
      "    interrupt, change the permissions and answer approval requests;\n" +
      "  - a message starts a turn with the session's permissions (Plan = read-only; Full-auto from the phone only with a confirmation);\n" +
      "  - requests arrive here and on the phone: the first answer wins, 45 s with none = no;\n" +
      "  - the VPN does not protect from a model's mistake or from hostile text read from a file: that is why approvals stay;\n" +
      "  - every command is logged here (`eri remote log`) and on the server (without content);\n" +
      "  - turn it off with `eri remote disable`, or from ERI Chat/web with «Disconnect».",
    ask: "Type «yes» to turn it on: ",
    yes: ["yes", "y"],
    aborted: "Not enabled.",
    done: "Remote control is ON for this machine (`eri remote disable` to turn it off). It applies to eri sessions in a terminal.",
    off: "Remote control: off (`eri remote enable`).",
    on: "Remote control: ON on this machine (id {id}).",
    server: "Server: {x}",
    srvOn: "enabled",
    srvUnknown: "unreachable",
    syncOff: "Note: the session mirror is off, so nothing can be watched remotely.",
    disabled: "Remote control is off.",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");

export const REMOTE_SUBS: readonly string[] = ["enable", "disable", "status", "log", "pair", "unpair"];

export async function remoteCommand(sub: string, dir: string, lang: Lang, io: Io & { envToken?: string | null }, ask?: (q: string) => Promise<string>, arg?: string): Promise<number> {
  const s = T[lang];
  const out = (x: string) => io.stdout.write(`${x}\n`);
  if (!REMOTE_SUBS.includes(sub)) {
    io.stderr.write(`eri: ${s.usage}\n`);
    return EXIT_USAGE;
  }
  const cfg = readConfig(dir);
  const server = io.env.ERI_SERVER ?? cfg.server;
  const token = readToken(dir);
  const client = server && token ? new RemoteClient({ server, token, fetch: io.fetch }) : null;
  const st = readRemoteState(dir);

  if (sub === "log") {
    const rows = readRemoteLog(dir, 50);
    if (!rows.length) {
      out(s.logNone);
      return EXIT_OK;
    }
    out(s.logHead);
    for (const r of rows) {
      const t = new Date(r.ts * 1000).toISOString().replace("T", " ").slice(0, 19);
      out([t, (r.session || "-").slice(0, 8), r.cmd + (r.detail ? ` ${JSON.stringify(r.detail.slice(0, 120))}` : ""), r.decision ?? "-", r.result ?? "-"].join(" · "));
    }
    return EXIT_OK;
  }
  if (sub === "pair" || sub === "unpair") {
    if (sub === "unpair") {
      unpinKey(dir);
      out(s.unpaired);
      return EXIT_OK;
    }
    if (!io.stdin.isTTY || !io.stdout.isTTY || io.envToken) {
      io.stderr.write(`eri: ${s.notty}\n`);
      return EXIT_USAGE;
    }
    if (!arg || !validPublicKey(arg)) {
      io.stderr.write(`eri: ${s.pairUsage}\n`);
      return EXIT_USAGE;
    }
    out(fill(s.pairShow, { fp: fingerprintOf(arg) }));
    let yes = "";
    if (ask) yes = await ask(s.pairAsk);
    else {
      const rl = createInterface({ input: io.stdin, output: io.stdout });
      try {
        yes = await rl.question(s.pairAsk);
      } finally {
        rl.close();
      }
    }
    if (!(s.yes as readonly string[]).includes(yes.trim().toLowerCase())) {
      out(s.aborted);
      return EXIT_USAGE;
    }
    pinKey(dir, arg);
    out(remoteApprovalsOn(io.env) ? s.paired : s.pairedOff);
    return EXIT_OK;
  }
  if (sub === "status") {
    const pinned = readPinned(dir);
    out(pinned ? fill(s.pinned, { fp: pinned.fingerprint, on: remoteApprovalsOn(io.env) ? s.approvalsOn : s.approvalsOff }) : s.notPinned);
    out(st.enabled ? fill(s.on, { id: (st.machineId ?? "").slice(0, 10) }) : s.off);
    if (client) {
      const en = await client.enabled();
      out(fill(s.server, { x: `${new URL(server!).host} · ${en === null ? s.srvUnknown : en ? s.srvOn : s.srvOff}` }));
    } else out(s.needLogin);
    if (readSyncState(dir, io.env).disabled) out(s.syncOff);
    return EXIT_OK;
  }
  if (sub === "disable") {
    if (st.secret && client) await client.disarm(st.secret);
    writeRemoteState(dir, { enabled: false });
    out(s.disabled);
    return EXIT_OK;
  }
  // enable
  if (!client) {
    io.stderr.write(`eri: ${s.needLogin}\n`);
    return EXIT_AUTH;
  }
  if (!io.stdin.isTTY || !io.stdout.isTTY || io.envToken) {
    io.stderr.write(`eri: ${s.notty}\n`);
    return EXIT_USAGE;
  }
  if (readSyncState(dir, io.env).disabled) {
    io.stderr.write(`eri: ${s.nosync}\n`);
    return EXIT_USAGE;
  }
  const en = await client.enabled();
  if (en === null) {
    io.stderr.write(`eri: ${s.fail}\n`);
    return 1;
  }
  if (!en) {
    io.stderr.write(`eri: ${s.srvOff}\n`);
    return 1;
  }
  out(s.notice);
  let answer = "";
  if (ask) answer = await ask(s.ask);
  else {
    const rl = createInterface({ input: io.stdin, output: io.stdout });
    try {
      answer = await rl.question(s.ask);
    } finally {
      rl.close();
    }
  }
  if (!(s.yes as readonly string[]).includes(answer.trim().toLowerCase())) {
    out(s.aborted);
    return EXIT_USAGE;
  }
  const name = (io.env.ERI_DEVICE_NAME || readSyncState(dir, io.env).machineName).slice(0, 60);
  const r = await client.arm(name);
  if (r === "off") {
    io.stderr.write(`eri: ${s.srvOff}\n`);
    return 1;
  }
  if (r === "revoked") {
    io.stderr.write(`eri: ${s.revoked}\n`);
    return 1;
  }
  if (r === null) {
    io.stderr.write(`eri: ${s.fail}\n`);
    return 1;
  }
  writeRemoteState(dir, { enabled: true, machineId: r.machineId, secret: r.secret, enabledAt: Date.now() / 1000 });
  out(s.done);
  return EXIT_OK;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "remote",
  order: 5,
  desc: "see and drive this terminal session from ERI Chat and the web",
  subs: ["enable", "disable", "status", "log"],
  help: {
    it: `uso: eri remote enable|disable|status|log
  Una sessione eri si vede e si guida da ERI Chat e dal web (SPEC §771): spento di default, conferma digitata, permessi della sessione,
  approvazioni da telefono (45 s, poi no). \`log\` mostra i comandi arrivati.`,
    en: `usage: eri remote enable|disable|status|log
  An eri session is seen and driven from ERI Chat and the web (SPEC §771): off by default, typed confirmation, the session's permissions,
  approvals from the phone (45 s, then no). \`log\` shows the commands that arrived.`,
  },
  parse: ({ argv, i, out }) => {
    const a = argv[i];
    // no flags at all: enabling is a typed confirmation, never `--yes`
    if (!a.startsWith("-") && !out.sub) out.sub = a;
    else if (!a.startsWith("-") && out.sub === "pair" && !out.words) out.words = [a];
    else out.error ??= a;
    return 1;
  },
});
