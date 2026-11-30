/**
 * `eri completion bash|zsh|fish` (SPEC §485): shell completion for eri's OWN commands and flags only. The engine's
 * flags (Pi's `--model`, `-p`, …) are deliberately absent: they change with the engine's version and are in `eri --help`.
 * Static scripts, nothing is run when you press Tab. The table below is what `completion.test.ts` checks against the
 * argument parser, so a new command or flag that is not listed here fails a test instead of silently missing from Tab.
 */
export interface Flag {
  name: string;
  /** Takes a value: free text, or one of these words. */
  value?: true | readonly string[];
}
export interface Cmd {
  name: string;
  desc: string;
  subs?: readonly string[];
  flags?: readonly Flag[];
}

const SHARED: readonly Flag[] = [{ name: "--json" }, { name: "--space", value: true }, { name: "--personal" }, { name: "--yes" }];

export const GLOBAL_FLAGS: readonly Flag[] = [
  { name: "--color", value: ["truecolor", "256", "none"] },
  { name: "--lang", value: ["it", "en"] },
  { name: "--no-anim" },
  { name: "--access", value: ["ask", "auto", "plan", "bypass"] },
  { name: "--profile", value: true },
  { name: "--space", value: true },
  { name: "--ticket", value: true },
  { name: "--version" },
  { name: "--help" },
];

export const COMMANDS: readonly Cmd[] = [
  { name: "login", desc: "connect to an ERI server", flags: [{ name: "--provider", value: true }, { name: "--no-provider" }, { name: "--pair", value: true }, { name: "--model", value: true }, { name: "--base-url", value: true }, { name: "--token-stdin" }, { name: "--no-verify" }, { name: "--local" }] },
  { name: "logout", desc: "revoke the token and forget it" },
  { name: "update", desc: "install the latest eri", flags: [{ name: "--check" }] },
  { name: "doctor", desc: "check server, token, models, spend and the mirror" },
  { name: "sync", desc: "the read-only mirror of this terminal's sessions", subs: ["status", "pause", "resume", "enable", "disable", "purge"], flags: [{ name: "--here" }, { name: "--ci" }] },
  { name: "remote", desc: "see and drive this terminal session from ERI Chat and the web", subs: ["enable", "disable", "status", "log"] },
  { name: "about", desc: "what eri is built on", flags: [{ name: "--license" }] },
  { name: "ask", desc: "one answer on stdout", flags: SHARED },
  { name: "task", desc: "tasks: add, list, done", subs: ["add", "list", "done"], flags: [...SHARED, { name: "--due", value: true }, { name: "--when", value: ["today", "overdue", "week"] }, { name: "--all" }] },
  { name: "note", desc: "notes: add, search", subs: ["add", "search"], flags: [...SHARED, { name: "--title", value: true }] },
  { name: "agenda", desc: "calendar: today or the week", subs: ["today", "week"], flags: SHARED },
  { name: "profile", desc: "servers, people and spaces", subs: ["list", "add", "use", "rm", "trailers", "set-trailers", "roles", "set-role"], flags: [{ name: "--server", value: true }, { name: "--space", value: true }, { name: "--model", value: true }, { name: "--yes" }] },
  { name: "brain", desc: "personal data in the terminal", subs: ["personal"], flags: [{ name: "--yes" }] },
  { name: "model", desc: "where the model comes from: server, local, your API key", subs: ["status", "use", "add-endpoint", "rm-endpoint", "doctor"], flags: [{ name: "--base-url", value: true }, { name: "--model", value: true }, { name: "--key-env", value: true }, { name: "--context", value: true }, { name: "--price-in", value: true }, { name: "--price-out", value: true }, { name: "--no-tools" }] },
  { name: "key", desc: "your own API keys in the system keychain", subs: ["set", "rm", "status"], flags: [{ name: "--stdin" }] },
  { name: "acp", desc: "eri as an agent for editors (Agent Client Protocol)", flags: [{ name: "--access", value: ["ask", "auto", "plan"] }, { name: "--profile", value: true }] },
  { name: "completion", desc: "print a shell completion script", subs: ["bash", "zsh", "fish"] },
];

export const SHELLS = ["bash", "zsh", "fish"] as const;
export type Shell = (typeof SHELLS)[number];

const words = (xs: readonly string[]) => xs.join(" ");
const flagNames = (fs: readonly Flag[] = []) => fs.map((f) => f.name);
const valued = (fs: readonly Flag[]) => fs.filter((f): f is Flag & { value: readonly string[] } => Array.isArray(f.value));
const q = (s: string) => s.replace(/['\\]/g, "");

function bash(): string {
  const allFlags = [...GLOBAL_FLAGS, ...COMMANDS.flatMap((c) => c.flags ?? [])];
  const enums = [...new Map(valued(allFlags).map((f) => [f.name, f.value])).entries()];
  const free = [...new Set(allFlags.filter((f) => f.value === true).map((f) => f.name))];
  return `# eri completion for bash: source <(eri completion bash)
_eri() {
  local cur="\${COMP_WORDS[COMP_CWORD]}" prev="\${COMP_WORDS[COMP_CWORD-1]}" cmd="" at=0 i
  COMPREPLY=()
  for ((i = 1; i < COMP_CWORD; i++)); do
    case "\${COMP_WORDS[i]}" in -*) ;; *) cmd="\${COMP_WORDS[i]}"; at=$i; break ;; esac
  done
  case "$prev" in
${enums.map(([n, v]) => `    ${n}) COMPREPLY=($(compgen -W "${words(v)}" -- "$cur")); return ;;`).join("\n")}
    ${free.join("|")}) return ;;
  esac
  if [[ -z "$cmd" ]]; then
    COMPREPLY=($(compgen -W "${words(COMMANDS.map((c) => c.name))} ${words(flagNames(GLOBAL_FLAGS))}" -- "$cur"))
    return
  fi
  local subs="" flags=""
  case "$cmd" in
${COMMANDS.map((c) => `    ${c.name}) subs="${words(c.subs ?? [])}"; flags="${words(flagNames(c.flags))}" ;;`).join("\n")}
    *) return ;;
  esac
  if [[ -n "$subs" && $COMP_CWORD -eq $((at + 1)) && "$cur" != -* ]]; then
    COMPREPLY=($(compgen -W "$subs" -- "$cur"))
  elif [[ "$cmd" == brain && "\${COMP_WORDS[at+1]}" == personal && $COMP_CWORD -eq $((at + 2)) ]]; then
    COMPREPLY=($(compgen -W "on off status" -- "$cur"))
  elif [[ "$cur" == -* ]]; then
    COMPREPLY=($(compgen -W "$flags --profile --lang --color" -- "$cur"))
  fi
}
complete -F _eri eri
`;
}

function zsh(): string {
  const allFlags = [...GLOBAL_FLAGS, ...COMMANDS.flatMap((c) => c.flags ?? [])];
  const enums = [...new Map(valued(allFlags).map((f) => [f.name, f.value])).entries()];
  const free = [...new Set(allFlags.filter((f) => f.value === true).map((f) => f.name))];
  return `#compdef eri
# eri completion for zsh: source <(eri completion zsh)   (or save it as _eri on your $fpath)
_eri() {
  local cmd="" at=0 i
  for ((i = 2; i < CURRENT; i++)); do
    [[ \${words[i]} != -* ]] && { cmd=\${words[i]}; at=$i; break; }
  done
  case \${words[CURRENT-1]} in
${enums.map(([n, v]) => `    ${n}) compadd -- ${words(v)}; return ;;`).join("\n")}
    ${free.join("|")}) return ;;
  esac
  if [[ -z $cmd ]]; then
    compadd -- ${words(COMMANDS.map((c) => c.name))} ${words(flagNames(GLOBAL_FLAGS))}
    return
  fi
  local -a subs flags
  case $cmd in
${COMMANDS.map((c) => `    ${c.name}) subs=(${words(c.subs ?? [])}); flags=(${words(flagNames(c.flags))}) ;;`).join("\n")}
    *) return ;;
  esac
  if (( \${#subs} && CURRENT == at + 1 )) && [[ $PREFIX != -* ]]; then
    compadd -- $subs
  elif [[ $cmd == brain && \${words[at+1]} == personal && CURRENT -eq at+2 ]]; then
    compadd -- on off status
  elif [[ $PREFIX == -* ]]; then
    compadd -- $flags --profile --lang --color
  fi
}
if [ "$funcstack[1]" = "_eri" ]; then _eri "$@"; else compdef _eri eri; fi
`;
}

function fish(): string {
  const flagLine = (cond: string, f: Flag) => {
    const long = f.name.replace(/^--/, "");
    const v = Array.isArray(f.value) ? ` -xa '${words(f.value)}'` : f.value ? " -x" : "";
    return `complete -c eri ${cond} -l ${long}${v}`;
  };
  const lines = [
    "# eri completion for fish: eri completion fish | source",
    "complete -c eri -f",
    ...GLOBAL_FLAGS.map((f) => flagLine("", f)),
    ...COMMANDS.map((c) => `complete -c eri -n '__fish_use_subcommand' -a '${c.name}' -d '${q(c.desc)}'`),
  ];
  for (const c of COMMANDS) {
    const seen = `__fish_seen_subcommand_from ${c.name}`;
    for (const sub of c.subs ?? []) {
      lines.push(`complete -c eri -n '${seen}; and test (count (commandline -opc)) -eq 2' -a '${sub}'`);
    }
    if (c.name === "brain") lines.push(`complete -c eri -n '${seen}; and __fish_seen_subcommand_from personal' -a 'on off status'`);
    for (const f of c.flags ?? []) lines.push(flagLine(`-n '${seen}'`, f));
  }
  return `${lines.join("\n")}\n`;
}

export function completionScript(shell: string): string | null {
  switch (shell) {
    case "bash":
      return bash();
    case "zsh":
      return zsh();
    case "fish":
      return fish();
    default:
      return null;
  }
}
