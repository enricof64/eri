// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Masked keyboard input for a value the model must never see (docs/design/2026-11-17-conversational-setup.md §13.1).
 *
 * `MaskedLine` is a pure state machine over the raw terminal data Pi hands to `onTerminalInput`: it collects what the
 * person types or pastes (bracketed paste included), edits with Backspace, ends on Enter, cancels on Esc or Ctrl-C, and
 * only ever shows `*` characters. The value lives in this object for the length of one prompt and is wiped by `clear()`.
 * Nothing here writes to a file, a log or the session.
 */
const PASTE_START = "\u001b[200~";
const PASTE_END = "\u001b[201~";

export class MaskedLine {
  private chars: string[] = [];
  private inPaste = false;
  done = false;
  cancelled = false;

  /** Feed one chunk of terminal data. Returns true while the prompt is still open. */
  feed(data: string): boolean {
    if (this.done) return false;
    let s = data;
    while (s.length > 0 && !this.done) {
      if (this.inPaste) {
        const end = s.indexOf(PASTE_END);
        const chunk = end >= 0 ? s.slice(0, end) : s;
        for (const c of chunk) if (c !== "\r" && c !== "\n") this.chars.push(c);      // a pasted newline is not Enter
        if (end < 0) return true;
        this.inPaste = false;
        s = s.slice(end + PASTE_END.length);
        continue;
      }
      if (s.startsWith(PASTE_START)) { this.inPaste = true; s = s.slice(PASTE_START.length); continue; }
      const c = [...s][0]!;
      s = s.slice(c.length);
      if (c === "\r" || c === "\n") this.done = true;
      else if (c === "\u0003" || c === "\u001b") { this.cancelled = true; this.done = true; }     // Ctrl-C, Esc
      else if (c === "\u007f" || c === "\b") this.chars.pop();
      else if (c >= " " && c !== "\u007f") this.chars.push(c);
      // any other control sequence (arrows...) is ignored, never inserted
      if (c === "\u001b" && !this.done) continue;
    }
    return !this.done;
  }

  get length(): number { return this.chars.length; }
  /** What may be displayed: one `*` per character, capped. */
  get masked(): string { return "*".repeat(Math.min(this.chars.length, 40)); }
  /** The typed value. Call once, after `done`, then `clear()`. */
  take(): string { return this.cancelled ? "" : this.chars.join(""); }
  clear(): void { this.chars.length = 0; }
}
