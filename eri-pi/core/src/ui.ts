// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The terminal face of a session: QuERI's header with its start-up sweep, the
 * mini-QuERI working indicator and the activity line (plan §7.1–7.3).
 * Everything here is TUI-only: in print, JSON and RPC mode (the runner) it
 * registers nothing visible.
 *
 * Motion follows decision 7: 12 fps in a local truecolor terminal, 6 over
 * ssh, none on 256 colours, without colour or with `--no-anim`. Timers start
 * in `session_start`, never in the factory, and stop at `session_shutdown`.
 */
import { homedir } from "node:os";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { VERSION as PI_VERSION } from "@earendil-works/pi-coding-agent";
import { IDLE, activityText, reduce, type Activity, type ActivityEvent } from "./activity.ts";
import { headerLines, type HeaderFacts, type Styler } from "./header.ts";
import type { Lang } from "./i18n.ts";
import { projectLabel, tildify } from "./project.ts";
import { SWEEP_MS, animationFps, detectColorLevel, miniQueriFrames, renderQueriSweep, type ColorLevel } from "./queri.ts";

export interface UiOptions {
  eriVersion: string;
  lang: Lang;
  color?: string;
  noAnim?: boolean;
  env: NodeJS.ProcessEnv;
}

/** Shared with other parts of the layer (the approval prompt moves the line to «waiting»). */
export interface ActivityBus {
  emit(ev: ActivityEvent): void;
}

export function installUi(pi: ExtensionAPI, o: UiOptions): ActivityBus {
  let header: { facts: HeaderFacts; rerender: () => void } | null = null;
  let activity: Activity = IDLE;
  let ctxRef: ExtensionContext | null = null;
  let level: ColorLevel = "none";
  let ticker: ReturnType<typeof setInterval> | null = null;
  let sweep: ReturnType<typeof setInterval> | null = null;

  const showLine = () => {
    const ctx = ctxRef;
    if (!ctx || ctx.mode !== "tui") return;
    const text = activityText(activity, Date.now(), o.lang);
    ctx.ui.setWorkingMessage(text ?? undefined);
  };
  const stopTicker = () => {
    if (ticker) clearInterval(ticker);
    ticker = null;
  };
  const bus: ActivityBus = {
    emit(ev) {
      activity = reduce(activity, ev, Date.now());
      if (activity.phase === "idle") {
        stopTicker();
      } else if (!ticker && ctxRef?.mode === "tui") {
        // the seconds move even when no event arrives (a long prefill, a slow tool)
        ticker = setInterval(showLine, 500);
        ticker.unref?.();
      }
      showLine();
    },
  };

  pi.on("agent_start", () => bus.emit({ type: "agent_start" }));
  pi.on("agent_end", () => bus.emit({ type: "agent_end" }));
  pi.on("turn_start", () => bus.emit({ type: "turn_start" }));
  pi.on("message_update", (e) => bus.emit({ type: "message_update", assistantMessageEvent: e.assistantMessageEvent as { type?: string } }));
  pi.on("message_end", (e) => bus.emit({ type: "message_end", message: e.message as never }));
  pi.on("tool_execution_start", (e) => bus.emit({ type: "tool_execution_start", toolName: e.toolName, parentToolCallId: e.parentToolCallId }));
  pi.on("tool_execution_end", (e) => bus.emit({ type: "tool_execution_end", parentToolCallId: (e as { parentToolCallId?: string }).parentToolCallId }));
  pi.on("session_before_compact", () => bus.emit({ type: "compaction", running: true }));
  pi.on("session_compact", () => bus.emit({ type: "compaction", running: false }));

  // the header shows the current model: follow /model and Ctrl+P
  pi.on("model_select", (event) => {
    if (!header) return;
    header.facts.model = event.model.id;
    header.rerender();
  });

  pi.on("session_shutdown", () => {
    stopTicker();
    if (sweep) clearInterval(sweep);
    sweep = null;
    ctxRef = null;
  });

  pi.on("session_start", (_event, ctx) => {
    ctxRef = ctx;
    // TUI only: print, JSON and RPC (the runner) never get a splash
    if (ctx.mode !== "tui") return;
    level = detectColorLevel(o.env, o.color);
    const fps = animationFps(o.env, level, { noAnim: o.noAnim, tty: !!process.stdout.isTTY });
    const facts: HeaderFacts = {
      eriVersion: o.eriVersion,
      piVersion: PI_VERSION,
      project: projectLabel(ctx.cwd),
      model: ctx.model?.id ?? null,
      cwd: tildify(ctx.cwd, o.env.HOME || homedir()),
    };
    ctx.ui.setTitle(`eri - ${projectLabel(ctx.cwd).split(" · ")[0]}`);
    if (fps > 0) ctx.ui.setWorkingIndicator({ frames: miniQueriFrames(level), intervalMs: Math.round(1000 / Math.min(fps, 10)) });

    let progress = fps > 0 ? 0 : 1;
    ctx.ui.setHeader((tui, theme) => {
      const style: Styler = {
        accent: (s) => theme.fg("accent", s),
        muted: (s) => theme.fg("muted", s),
        dim: (s) => theme.fg("dim", s),
        bold: (s) => theme.bold(s),
      };
      const mine = { facts, rerender: () => tui.requestRender() };
      header = mine;
      if (fps > 0 && !sweep) {
        const started = Date.now();
        sweep = setInterval(() => {
          progress = Math.min(1, (Date.now() - started) / SWEEP_MS);
          tui.requestRender();
          if (progress >= 1 && sweep) {
            clearInterval(sweep);
            sweep = null;
          }
        }, Math.round(1000 / fps));
        sweep.unref?.();
      }
      return {
        render: (width: number) =>
          headerLines(facts, width, {
            level,
            appearance: theme.appearance,
            lang: o.lang,
            style,
            duck: renderQueriSweep(level, theme.appearance, progress),
          }),
        invalidate() {},
        dispose() {
          if (header === mine) header = null;
        },
      };
    });
  });

  return bus;
}
