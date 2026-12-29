// SPDX-License-Identifier: MPL-2.0
// «Save» bar for editable settings: it exists in the DOM only while something differs from what was last
// saved, and shows Cancel (revert), Save and the saving state. The state machine is pure (SaveState) so
// it is unit-tested; mountSaveBar() is the thin DOM layer.
import { t } from './i18n.js';

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** Tracks a settings form: `saved` (last stored value) vs `draft` (what is on screen). */
export class SaveState {
  constructor(initial) { this.saved = structuredClone(initial); this.draft = structuredClone(initial); this.status = 'idle'; this.error = ''; }
  get dirty() { return !same(this.saved, this.draft); }
  /** Bar visible: dirty, or a save in flight / failed (so the failure is not lost). */
  get visible() { return this.dirty || this.status === 'saving' || this.status === 'error'; }
  edit(draft) { this.draft = structuredClone(draft); if (this.status !== 'saving') { this.status = 'idle'; this.error = ''; } return this; }
  cancel() { this.draft = structuredClone(this.saved); this.status = 'idle'; this.error = ''; return this.draft; }
  begin() { if (!this.dirty || this.status === 'saving') return false; this.status = 'saving'; this.error = ''; return true; }
  succeed() { this.saved = structuredClone(this.draft); this.status = 'idle'; this.error = ''; }
  fail(message) { this.status = 'error'; this.error = String(message || ''); }
}

/**
 * Mount a bar in `host` (it should be `position: relative` or a flow container). `onSave(draft)` returns a
 * promise; `onCancel(saved)` lets the form redraw with the stored values. Returns {state, edit(draft)}.
 */
export function mountSaveBar(host, initial, { onSave, onCancel }) {
  const state = new SaveState(initial);
  const bar = document.createElement('div');
  bar.className = 'savebar'; bar.hidden = true; bar.setAttribute('role', 'region'); bar.setAttribute('aria-label', t('common.unsaved_changes'));
  bar.innerHTML = `<span class="savebar-msg" role="status" aria-live="polite"></span>
    <button type="button" class="btn btn--ghost" data-sb-cancel></button>
    <button type="button" class="btn btn--primary" data-sb-save></button>`;
  host.append(bar);
  const msg = bar.querySelector('.savebar-msg'), cancel = bar.querySelector('[data-sb-cancel]'), save = bar.querySelector('[data-sb-save]');
  cancel.textContent = t('common.cancel');
  const paint = () => {
    bar.hidden = !state.visible;
    const busy = state.status === 'saving';
    save.disabled = busy; cancel.disabled = busy;
    save.textContent = busy ? t('common.saving') : t('common.save');
    msg.textContent = state.status === 'error' ? t('common.save_failed', { message: state.error }) : t('common.unsaved_changes');
    bar.dataset.state = state.status;
  };
  cancel.onclick = () => { onCancel?.(state.cancel()); paint(); };
  save.onclick = async () => {
    if (!state.begin()) return;
    paint();
    try { await onSave(state.draft); state.succeed(); } catch (e) { state.fail(e?.message); }
    paint();
  };
  paint();
  return { state, edit(draft) { state.edit(draft); paint(); } };
}
