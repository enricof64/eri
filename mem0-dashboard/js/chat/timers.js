// SPDX-License-Identifier: AGPL-3.0-only
/**
 * In-chat timers of the web chat (docs/brain-assist/SPEC.md §33) — the pure
 * part, covered by tests/timers.test.mjs. No DOM here.
 *
 * An assistant message carries `timers: [{id, label, note, duration_s,
 * started_at, ends_at, remaining_s, state, phone, server_now}]`. The end time
 * is the SERVER's: `server_now` (when the list was read) gives the offset
 * between the server clock and this browser's, so every device counts down
 * to the same second.
 *
 * One alarm only: a timer with `phone: true` rings in the phone's Clock app,
 * the card is only a view (no pause, no +1 min, no sound here). Without a
 * phone the card IS the timer: it rings in the browser when it reaches zero
 * while the page watched it run (never when a finished timer is reopened).
 */

const STATES = ['running', 'paused', 'done', 'cancelled'];

/** A well-formed timer from the network, or null. `nowMs` = when it arrived. */
export function cleanTimer(raw, nowMs = Date.now()) {
  if (!raw || typeof raw !== 'object' || typeof raw.id !== 'string' || !raw.id) return null;
  const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
  const serverNow = num(raw.server_now);
  return {
    id: raw.id,
    label: String(raw.label || '').trim() || 'Timer',
    note: String(raw.note || '').trim(),
    durationS: Math.max(0, num(raw.duration_s) || 0),
    endsAt: num(raw.ends_at),
    remainingS: Math.max(0, num(raw.remaining_s) || 0),
    state: STATES.includes(raw.state) ? raw.state : 'done',
    phone: raw.phone === true,
    // seconds to ADD to this browser's clock to get the server's
    offset: serverNow === null ? 0 : serverNow - nowMs / 1000,
  };
}

/** Seconds left now (whole seconds, rounded up: «0:01» until the very end). */
export function remaining(tm, nowMs = Date.now()) {
  if (!tm) return 0;
  if (tm.state === 'running' && tm.endsAt !== null) {
    return Math.max(0, Math.ceil(tm.endsAt - (nowMs / 1000 + tm.offset)));
  }
  return tm.state === 'paused' ? Math.ceil(tm.remainingS) : 0;
}

/** The state to show now: a running timer at zero is finished. */
export function liveState(tm, nowMs = Date.now()) {
  if (!tm) return 'done';
  if (tm.state === 'running' && remaining(tm, nowMs) <= 0) return 'done';
  return tm.state;
}

/** 0…1, how much of the timer has gone. */
export function progress(tm, nowMs = Date.now()) {
  if (!tm || !tm.durationS) return 1;
  const st = liveState(tm, nowMs);
  if (st === 'done') return 1;
  return Math.min(1, Math.max(0, 1 - remaining(tm, nowMs) / tm.durationS));
}

/** «9:00», «1:05:09». */
export function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

/** Which buttons the card shows (a read-only conversation shows none). */
export function controls(tm, { readOnly = false, nowMs = Date.now() } = {}) {
  const st = liveState(tm, nowMs);
  if (readOnly || (st !== 'running' && st !== 'paused')) return [];
  if (tm.phone) return ['cancel'];                // the Clock app owns pause and +1 min
  return [st === 'running' ? 'pause' : 'resume', 'add', 'cancel'];
}

/** Any timer still counting down (the page keeps a 1 s ticker while true). */
export function anyRunning(timers, nowMs = Date.now()) {
  return (timers || []).some(tm => liveState(tm, nowMs) === 'running');
}

/**
 * Decides when the browser rings. A timer rings once, only if this page saw
 * it running and then reach zero, and only if no phone Clock timer is behind
 * it. `rung` is a Set of ids (kept by the caller, also across reloads).
 */
export class AlarmBook {
  constructor(rung = new Set()) {
    this.rung = rung;
    this.seenRunning = new Set();
  }

  /** Returns the timers that must ring now (and marks them). */
  observe(timers, nowMs = Date.now()) {
    const out = [];
    for (const tm of timers || []) {
      if (!tm) continue;
      const st = liveState(tm, nowMs);
      if (st === 'running') { this.seenRunning.add(tm.id); continue; }
      if (st === 'done' && !tm.phone && this.seenRunning.has(tm.id) && !this.rung.has(tm.id)) {
        this.rung.add(tm.id);
        out.push(tm);
      }
      if (st !== 'running') this.seenRunning.delete(tm.id);
    }
    return out;
  }
}

/** The rung ids as stored (newest 100 only). */
export function serializeRung(set) {
  return JSON.stringify([...set].slice(-100));
}

export function parseRung(raw) {
  try {
    const a = JSON.parse(raw || '[]');
    return new Set(Array.isArray(a) ? a.filter(x => typeof x === 'string') : []);
  } catch { return new Set(); }
}
