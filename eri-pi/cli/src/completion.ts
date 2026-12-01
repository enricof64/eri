// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri completion bash|zsh|fish` (SPEC §485): shell completion for eri's OWN commands and flags only. The engine's
 * flags (Pi's `--model`, `-p`, …) are deliberately absent: they change with the engine's version and are in `eri --help`.
 * Static scripts, nothing is run when you press Tab. The commands come from the registry (registry.ts): `completion.test.ts` checks them against the
 * argument parser, so a command or flag that the parser does not accept fails a test.
 */
import "./commands.ts";
import { commands, globalFlagSpecs, registerCommand, type Flag } from "./registry.ts";
export type { Flag } from "./registry.ts";

const BASE_GLOBAL_FLAGS: readonly Flag[] = [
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

/** The flags of every run: the common ones above plus those a module registered (registry.ts). */
export const globalFlags = (): readonly Flag[] => [...BASE_GLOBAL_FLAGS, ...globalFlagSpecs().map((f): Flag => ({ name: f.name, value: f.values ?? true }))];

export const SHELLS = ["bash", "zsh", "fish"] as const;
export type Shell = (typeof SHELLS)[number];

const words = (xs: readonly string[]) => xs.join(" ");
const flagNames = (fs: readonly Flag[] = []) => fs.map((f) => f.name);
const valued = (fs: readonly Flag[]) => fs.filter((f): f is Flag & { value: readonly string[] } => Array.isArray(f.value));
const q = (s: string) => s.replace(/['\\]/g, "");

function bash(): string {
  const allFlags = [...globalFlags(), ...commands().flatMap((c) => c.flags ?? [])];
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
    COMPREPLY=($(compgen -W "${words(commands().map((c) => c.name))} ${words(flagNames(globalFlags()))}" -- "$cur"))
    return
  fi
  local subs="" flags=""
  case "$cmd" in
${commands().map((c) => `    ${c.name}) subs="${words(c.subs ?? [])}"; flags="${words(flagNames(c.flags))}" ;;`).join("\n")}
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
  const allFlags = [...globalFlags(), ...commands().flatMap((c) => c.flags ?? [])];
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
    compadd -- ${words(commands().map((c) => c.name))} ${words(flagNames(globalFlags()))}
    return
  fi
  local -a subs flags
  case $cmd in
${commands().map((c) => `    ${c.name}) subs=(${words(c.subs ?? [])}); flags=(${words(flagNames(c.flags))}) ;;`).join("\n")}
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
    ...globalFlags().map((f) => flagLine("", f)),
    ...commands().map((c) => `complete -c eri -n '__fish_use_subcommand' -a '${c.name}' -d '${q(c.desc)}'`),
  ];
  for (const c of commands()) {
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

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "completion",
  order: 16,
  desc: "print a shell completion script",
  subs: ["bash", "zsh", "fish"],
  help: {
    it: `uso: eri completion bash|zsh|fish
  Stampa lo script di completamento dei comandi e delle opzioni di eri (es. \`source <(eri completion bash)\`).`,
    en: `usage: eri completion bash|zsh|fish
  Prints the completion script for eri's own commands and options (e.g. \`source <(eri completion bash)\`).`,
  },
  parse: ({ argv, i, out }) => {
    const a = argv[i];
    if (!a.startsWith("-") && !out.sub) out.sub = a;
    else out.error ??= a;
    return 1;
  },
});
