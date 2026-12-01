// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Process and path helpers that differ on Windows, as pure functions with an injectable platform so that Linux CI
 * runs them (nobody has run eri on a real Windows machine yet; SPEC §672).
 */
import { spawn } from "node:child_process";
import { posix, win32 } from "node:path";

/** How the whole tree of a process is ended: a process group on POSIX, `taskkill /T` on Windows (a child of `cmd.exe` is not reached by `kill`). */
export function killPlan(pid: number, platform: NodeJS.Platform = process.platform): { cmd: string; args: string[] } | { group: number } {
  return platform === "win32" ? { cmd: "taskkill", args: ["/pid", String(pid), "/T", "/F"] } : { group: -pid };
}

/** Ends `pid` and what it started. `detached` must have been set at spawn on POSIX (its own group). Never throws. */
export function killTree(pid: number, signal: NodeJS.Signals = "SIGKILL", platform: NodeJS.Platform = process.platform): void {
  const k = killPlan(pid, platform);
  try {
    if ("group" in k) process.kill(k.group, signal);
    else spawn(k.cmd, k.args, { stdio: "ignore", windowsHide: true }).on("error", () => {}).unref();
  } catch {
    // already gone
  }
}

/** Is `p` the folder `root` or inside it? Windows paths compare without case and with either slash. */
export function isUnder(p: string, root: string, platform: NodeJS.Platform = process.platform): boolean {
  const w = platform === "win32";
  const m = w ? win32 : posix;
  const norm = (x: string) => (w ? m.resolve(x).toLowerCase() : m.resolve(x));
  const a = norm(p);
  const r = norm(root).replace(/[\\/]+$/, "");
  return a === r || a.startsWith(r + m.sep) || (w && a.startsWith(`${r}/`));
}

/** The command that opens `url` in the person's browser, or null when there plainly is none (a server, ssh, CI). */
export function browserCommand(url: string, platform: NodeJS.Platform, env: Record<string, string | undefined>): { cmd: string; args: string[] } | null {
  if (env.TERMUX_VERSION) return { cmd: "termux-open-url", args: [url] };
  if (platform === "darwin") return { cmd: "open", args: [url] };
  // no shell and no `start`: nothing in the URL is ever interpreted by cmd.exe
  if (platform === "win32") return { cmd: "rundll32", args: ["url.dll,FileProtocolHandler", url] };
  if (platform === "linux" && (env.DISPLAY || env.WAYLAND_DISPLAY) && !env.SSH_CONNECTION) return { cmd: "xdg-open", args: [url] };
  return null;
}
