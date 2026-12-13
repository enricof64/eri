// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The early read of the picked files (SPEC §894.3) — pure model, no DOM, so node:test covers it.
 *
 * A file on a cloud or document provider (Drive, Nextcloud, the OS files app) can take seconds to open, and the
 * composer used to look ready while nothing had been read: the file was only opened at send. Now the composer
 * follows its file list through `sync(files)`: each new File is read at once, its chip is `reading`, then `ready`,
 * or `failed` (the chip stays, the X removes it, one notice). The send waits for `allReady`. The bytes read are kept
 * up to `cacheBytes` in all and taken by the send (`take`) so it does not read them again.
 * Same contract as Android and iOS (`AttachmentLoad`, ConversationVmAttachments.kt).
 */
export const CACHE_BYTES = 32 * 1024 * 1024;
export const READING = 'reading', READY = 'ready', FAILED = 'failed';

const readFile = async f => new Uint8Array(await f.arrayBuffer());

export function createLoads({ read = readFile, cacheBytes = CACHE_BYTES } = {}) {
  const states = new Map();   // File -> READING | READY | FAILED
  const cache = new Map();    // File -> Uint8Array (only what fits in `cacheBytes`)
  let onChange = () => {}, onFailed = () => {};
  const cached = () => { let n = 0; for (const b of cache.values()) n += b.length; return n; };

  const api = {
    /** The host's hooks: `onChange()` after any state moved, `onFailed(file)` once per unreadable file. */
    configure(h = {}) {
      if (typeof h.onChange === 'function') onChange = h.onChange;
      if (typeof h.onFailed === 'function') onFailed = h.onFailed;
    },
    /** Follow `files`: start the read of each new one, forget those that left the composer. */
    sync(files) {
      const keep = new Set(files || []);
      let moved = false;
      for (const f of [...states.keys()]) if (!keep.has(f)) { states.delete(f); cache.delete(f); moved = true; }
      for (const f of keep) {
        if (states.has(f)) continue;
        states.set(f, READING); moved = true;
        Promise.resolve().then(() => read(f)).then(
          bytes => {
            if (states.get(f) !== READING) return;            // gone (removed, sent) while it was being read
            if (cached() + bytes.length <= cacheBytes) cache.set(f, bytes);
            states.set(f, READY); onChange();
          },
          () => {
            if (states.get(f) !== READING) return;
            states.set(f, FAILED); onChange(); onFailed(f);
          });
      }
      if (moved) onChange();
    },
    /** `reading` | `ready` | `failed`, or undefined for a file not followed (counts as ready). */
    state: f => states.get(f),
    /** True when every file can go: none being read, none unreadable (an untracked one counts as ready). */
    allReady: files => (files || []).every(f => { const s = states.get(f); return s === undefined || s === READY; }),
    /** The bytes read at the pick, handed over once (the send's own read is the fallback), or null. */
    take(f) { const b = cache.get(f) || null; cache.delete(f); return b; },
  };
  return api;
}
