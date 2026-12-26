// SPDX-License-Identifier: MPL-2.0
/** The context-window arithmetic of the `eri` model provider, kept free of Pi so the Pi-free CLI entry (`lite.ts`) can use it. */

export const DEFAULT_CONTEXT_MARGIN = 0.15;
export const MAX_CONTEXT_MARGIN = 0.5;

/** The window Pi is given: the backend's context minus the margin, never above it. */
export function effectiveWindow(backendCtx: number, margin: number = DEFAULT_CONTEXT_MARGIN): number {
  const ctx = Math.max(0, Math.floor(backendCtx));
  const m = Math.min(MAX_CONTEXT_MARGIN, Math.max(0, Number.isFinite(margin) ? margin : DEFAULT_CONTEXT_MARGIN));
  return Math.min(ctx, Math.floor(ctx * (1 - m)));
}
