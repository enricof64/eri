/**
 * `eri remote enable|disable|status` (SPEC §580): the per-machine switch for remote control of this terminal's
 * sessions from the web. Off by default. `enable` is refused without a terminal and with `ERI_TOKEN` from the
 * environment, and always asks the person to type a confirmation: there is no `--yes`.
 */
import { createInterface } from "node:readline/promises";
import { RemoteClient, fingerprintOf, pinKey, readPinned, readRemoteState, readSyncState, remoteApprovalsOn, unpinKey, validPublicKey, writeRemoteState, type Lang } from "@enricof64/eri-pi";
import { EXIT_AUTH, EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import { readConfig, readToken } from "./store.ts";

const T = {
  it: {
    usage: "uso: eri remote enable|disable|status|pair CHIAVE|unpair",
    pairUsage: "uso: eri remote pair CHIAVE_PUBBLICA_BASE64 (la chiave che l'app mostra, 32 byte Ed25519)",
    pairShow: "Chiave del telefono. Impronta:\n  {fp}\nConfrontala CON QUELLA MOSTRATA SULL'APP (non su questo schermo soltanto).",
    pairAsk: "Le impronte coincidono? Scrivi «sì»: ",
    paired: "Chiave fissata. Con ERI_REMOTE_APPROVALS=1 un comando da web parte solo con la tua approvazione firmata dal telefono.",
    pairedOff: "Chiave fissata, ma le approvazioni remote sono SPENTE: servono anche ERI_REMOTE_APPROVALS=1 nell'ambiente. Finché non ci sono, un turno remoto resta in sola lettura.",
    unpaired: "Chiave del telefono rimossa: i turni remoti tornano in sola lettura.",
    pinned: "Approvazioni dal telefono: chiave {fp} ({on})",
    notPinned: "Approvazioni dal telefono: nessuna chiave fissata (`eri remote pair`): i turni remoti sono in sola lettura.",
    approvalsOn: "attive",
    approvalsOff: "spente: manca ERI_REMOTE_APPROVALS=1",
    needLogin: "Non collegato: esegui `eri login`.",
    notty: "Il controllo remoto si attiva solo da un terminale, a mano (non con -p, in pipe o con ERI_TOKEN da ambiente).",
    nosync: "Il controllo remoto richiede il mirror delle sessioni: `eri sync enable`.",
    srvOff: "Questo server non abilita il controllo remoto (CODE_CLI_REMOTE).",
    revoked: "Questa macchina e' stata revocata dal web: riammettila da ERI Code e riprova.",
    fail: "Non riesco a contattare il server (VPN?): riprova.",
    notice:
      "Controllo remoto di QUESTA macchina dal web (ERI Chat/Code):\n" +
      "  - la connessione e' in uscita verso il tuo server; non si apre nessuna porta;\n" +
      "  - una persona collegata al web con il suo login puo' scrivere un messaggio a una sessione di eri aperta qui;\n" +
      "  - quel messaggio avvia un turno in SOLA LETTURA: nessun comando, nessuna modifica, nessuna approvazione da remoto\n" +
      "    (puo' leggere file del progetto; la risposta finisce nel mirror, gia' oscurato);\n" +
      "  - spegni con `eri remote disable`, o dal web con «Revoca la macchina».",
    ask: "Scrivi «si» per attivare: ",
    yes: ["si", "sì", "yes", "y", "s"],
    aborted: "Non attivato.",
    done: "Controllo remoto ATTIVO per questa macchina (`eri remote disable` per spegnerlo). Vale per le sessioni eri in un terminale.",
    off: "Controllo remoto: spento (`eri remote enable`).",
    on: "Controllo remoto: ATTIVO su questa macchina (id {id}).",
    server: "Server: {x}",
    srvOn: "abilitato",
    srvUnknown: "irraggiungibile",
    syncOff: "Attenzione: il mirror delle sessioni e' spento, quindi da remoto non si vede nulla.",
    disabled: "Controllo remoto spento.",
  },
  en: {
    usage: "usage: eri remote enable|disable|status|pair KEY|unpair",
    pairUsage: "usage: eri remote pair PUBLIC_KEY_BASE64 (the key the app shows, 32-byte Ed25519)",
    pairShow: "The phone's key. Fingerprint:\n  {fp}\nCompare it WITH THE ONE THE APP SHOWS (not only on this screen).",
    pairAsk: "Do the fingerprints match? Type «yes»: ",
    paired: "Key pinned. With ERI_REMOTE_APPROVALS=1 a command from the web runs only with your approval signed by the phone.",
    pairedOff: "Key pinned, but remote approvals are OFF: they also need ERI_REMOTE_APPROVALS=1 in the environment. Until then a remote turn stays read-only.",
    unpaired: "Phone key removed: remote turns are read-only again.",
    pinned: "Approvals from the phone: key {fp} ({on})",
    notPinned: "Approvals from the phone: no key pinned (`eri remote pair`): remote turns are read-only.",
    approvalsOn: "on",
    approvalsOff: "off: ERI_REMOTE_APPROVALS=1 is missing",
    needLogin: "Not logged in: run `eri login`.",
    notty: "Remote control can only be turned on by hand, from a terminal (not with -p, piped, or with ERI_TOKEN from the environment).",
    nosync: "Remote control needs the session mirror: `eri sync enable`.",
    srvOff: "This server does not enable remote control (CODE_CLI_REMOTE).",
    revoked: "This machine was revoked from the web: allow it again in ERI Code, then retry.",
    fail: "Cannot reach the server (VPN?): try again.",
    notice:
      "Remote control of THIS machine from the web (ERI Chat/Code):\n" +
      "  - the connection is outbound to your own server; no port is opened;\n" +
      "  - a person signed in on the web with their own login can type a message to an eri session open here;\n" +
      "  - that message starts a READ-ONLY turn: no command, no edit, no approvals from remote\n" +
      "    (it can read files of the project; the answer goes to the mirror, already masked);\n" +
      "  - turn it off with `eri remote disable`, or from the web with «Revoke the machine».",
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

export const REMOTE_SUBS: readonly string[] = ["enable", "disable", "status", "pair", "unpair"];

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
