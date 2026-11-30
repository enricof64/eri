/**
 * `eri <command> --help` / `-h`: the usage of each sub-command, printed to stdout with exit 0 (before this, the
 * shell sub-commands answered «Unknown option: --help»). One table, it + en, in the style of `eri --help`.
 */
import type { Lang } from "@enricof64/eri-pi";

type Texts = Record<string, string>;

const IT: Texts = {
  ask: `uso: eri ask "domanda" [--json] [--space ID | --personal]
  Una risposta di ERI su stdout (senza testo legge lo stdin). Di default lavora nello spazio di LAVORO.
  --json            un solo documento JSON
  --space ID        lo spazio di lavoro da usare (anche ERI_SPACE o \`space\` in eri.json)
  --personal        lo spazio personale (chiede conferma la prima volta; --yes per confermare)
  uscita: 0 ok · 1 uso · 2 niente trovato · 3 server · 4 accesso · 5 serve l'app`,
  task: `uso: eri task add "titolo" [--due AAAA-MM-GG] | list [--when today|overdue|week] [--all] | done RIF
  add     crea un task          list   elenca i task aperti (--all anche i chiusi)
  done    completa il task con quel riferimento (titolo o parte)
  --json  --space ID  --personal  come in \`eri ask --help\``,
  note: `uso: eri note add "testo" [--title T] | search parole
  add     salva una nota        search cerca nelle note
  --json  --space ID  --personal  come in \`eri ask --help\``,
  agenda: `uso: eri agenda [today|week]
  Gli impegni di oggi (predefinito) o della settimana.
  --json  --space ID  --personal  come in \`eri ask --help\``,
  profile: `uso: eri profile list | add NOME [--server URL] [--space ID] [--model M] | use NOME | rm NOME [--yes] | trailers | set-trailers | roles | set-role plan|execute|review MODELLO|-
  Più server, persone o spazi: un profilo attivo alla volta. \`--profile NOME\` lo sceglie per un solo comando.`,
  completion: `uso: eri completion bash|zsh|fish
  Stampa lo script di completamento dei comandi e delle opzioni di eri (es. \`source <(eri completion bash)\`).`,
  brain: `uso: eri brain personal on|off|status [--yes]
  Accende o spegne i dati personali (task, note, agenda, memorie) per questo profilo. Spento di default.`,
  sync: `uso: eri sync status|pause|resume|enable|disable|purge  (--here per questa cartella, enable --ci per CI)
  Lo specchio in sola lettura delle sessioni di questo terminale verso il tuo server ERI.`,
  remote: `uso: eri remote enable|disable|status|log
  Una sessione eri si vede e si guida da ERI Chat e dal web (SPEC §771): spento di default, conferma digitata, permessi della sessione,
  approvazioni da telefono (45 s, poi no). \`log\` mostra i comandi arrivati.`,
  acp: `uso: eri acp [--access ask|auto|plan] [--profile NOME]
  eri come agente per gli editor che parlano l'Agent Client Protocol (Zed, JetBrains…): lo avvia l'editor, non si lancia a mano.
  Le richieste di permesso compaiono come finestra dell'editor. Serve prima \`eri login\`.`,
  doctor: `uso: eri doctor
  Controlla versioni, server, accesso, consulente, spesa e specchio delle sessioni (uscita 1 se c'è un problema).`,
  login: `uso: eri login [SERVER] [--provider ID|--no-provider] [--pair CODICE|QR] [--model ID] [--token-stdin] [--no-verify]
       eri login --local [--base-url URL] [--model ID]
  Collega eri a un server ERI, o a un modello locale (--local: llama.cpp, MLX, Ollama… senza server né token; senza --base-url cerca quello in esecuzione). Vedi \`eri --help\`.`,
  logout: `uso: eri logout
  Revoca l'accesso sul server e lo dimentica qui.`,
  update: `uso: eri update [--check]
  Installa l'ultima versione di eri pubblicata dal tuo server (--check: solo controlla).`,
  model: `uso: eri model [status] | use server|local|PROVIDER[/MODELLO] | add-endpoint NOME --base-url URL --model ID [--key-env VAR] [--context N] [--price-in X --price-out Y] | rm-endpoint NOME | doctor [--no-tools]
  Da dove viene il modello: il server ERI, un modello locale (llama.cpp, MLX, Ollama…) o una tua chiave API (OpenRouter, Anthropic, Gemini, Mistral, OpenAI).
  In sessione si cambia con /model; all'avvio eri --model local|server|provider/id. Funziona anche con il server spento. «doctor» controlla se il modello locale è adatto a un agente: raggiungibile, contesto reale, chiamate agli strumenti (--no-tools le salta).`,
  key: `uso: eri key set PROVIDER [--stdin] | rm PROVIDER | status   (PROVIDER: openrouter, anthropic, google, mistral, openai)
  Le tue chiavi API nel portachiavi del sistema (macOS Keychain, Secret Service su Linux; senza, un file 0600). La chiave si digita senza eco o arriva dallo stdin con --stdin, mai come argomento, e non si può rivedere.
  Poi scegli il modello con /model.`,
  about: `uso: eri about [--license]
  Versione, crediti e licenze (compreso Pi, MIT).`,
};

const EN: Texts = {
  ask: `usage: eri ask "question" [--json] [--space ID | --personal]
  One answer from ERI on stdout (without text it reads stdin). It works in the WORK space by default.
  --json            a single JSON document
  --space ID        the work space to use (also ERI_SPACE or \`space\` in eri.json)
  --personal        the personal space (asks once; --yes to confirm)
  exit: 0 ok · 1 usage · 2 nothing found · 3 server · 4 sign-in · 5 needs the app`,
  task: `usage: eri task add "title" [--due YYYY-MM-DD] | list [--when today|overdue|week] [--all] | done REF
  add     create a task         list   open tasks (--all includes closed ones)
  done    complete the task with that reference (title or part of it)
  --json  --space ID  --personal  as in \`eri ask --help\``,
  note: `usage: eri note add "text" [--title T] | search words
  add     save a note           search search the notes
  --json  --space ID  --personal  as in \`eri ask --help\``,
  agenda: `usage: eri agenda [today|week]
  Today's commitments (default) or this week's.
  --json  --space ID  --personal  as in \`eri ask --help\``,
  profile: `usage: eri profile list | add NAME [--server URL] [--space ID] [--model M] | use NAME | rm NAME [--yes] | trailers | set-trailers | roles | set-role plan|execute|review MODEL|-
  Several servers, people or spaces: one active profile at a time. \`--profile NAME\` picks one for a single command.`,
  completion: `usage: eri completion bash|zsh|fish
  Prints the completion script for eri's own commands and options (e.g. \`source <(eri completion bash)\`).`,
  brain: `usage: eri brain personal on|off|status [--yes]
  Turns personal data (tasks, notes, agenda, memories) on or off for this profile. Off by default.`,
  sync: `usage: eri sync status|pause|resume|enable|disable|purge  (--here for this folder, enable --ci for CI)
  The read-only mirror of this terminal's sessions to your ERI server.`,
  remote: `usage: eri remote enable|disable|status|log
  An eri session is seen and driven from ERI Chat and the web (SPEC §771): off by default, typed confirmation, the session's permissions,
  approvals from the phone (45 s, then no). \`log\` shows the commands that arrived.`,
  acp: `usage: eri acp [--access ask|auto|plan] [--profile NAME]
  eri as an agent for editors that speak the Agent Client Protocol (Zed, JetBrains…): the editor starts it, you do not run it by hand.
  Permission questions appear as the editor's own dialog. Needs \`eri login\` first.`,
  doctor: `usage: eri doctor
  Checks versions, server, sign-in, advisor, spend and the session mirror (exit 1 on a problem).`,
  login: `usage: eri login [SERVER] [--provider ID|--no-provider] [--pair CODE|QR] [--model ID] [--token-stdin] [--no-verify]
       eri login --local [--base-url URL] [--model ID]
  Connect eri to an ERI server, or to a local model (--local: llama.cpp, Ollama… no server, no token). See \`eri --help\`.`,
  logout: `usage: eri logout
  Revoke the token on the server and forget it here.`,
  update: `usage: eri update [--check]
  Install the latest eri published by your ERI server (--check: only look).`,
  model: `usage: eri model [status] | use server|local|PROVIDER[/MODEL] | add-endpoint NAME --base-url URL --model ID [--key-env VAR] [--context N] [--price-in X --price-out Y] | rm-endpoint NAME | doctor [--no-tools]
  Where the model comes from: the ERI server, a local model (llama.cpp, MLX, Ollama…) or your own API key (OpenRouter, Anthropic, Gemini, Mistral, OpenAI).
  In a session use /model; at start eri --model local|server|provider/id. It also works with the server off. «doctor» checks the local model is fit for an agent: reachable, real context, tool calling (--no-tools skips it).`,
  key: `usage: eri key set PROVIDER [--stdin] | rm PROVIDER | status   (PROVIDER: openrouter, anthropic, google, mistral, openai)
  Your own API keys in the system keychain (macOS Keychain, Secret Service on Linux; otherwise a 0600 file). The key is typed without echo or read from stdin with --stdin, never an argument, and cannot be shown again.
  Then pick the model with /model.`,
  about: `usage: eri about [--license]
  Version, credits and licences (including Pi, MIT).`,
};

/** The usage of `command`, or null for a command without a table entry (the default run, `version`). */
export function subcommandHelp(command: string, lang: Lang): string | null {
  return (lang === "it" ? IT : EN)[command] ?? null;
}
