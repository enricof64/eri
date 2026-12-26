// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the «Import from a file» section: loads the person's imports, drives the chunked upload, polls a running
 * check or import, and handles the buttons. It owns the `st.import` slice of the settings state and asks the settings controller to
 * repaint; it talks only to `source.importer`. Nothing it keeps is mail content: ids, states, counts.
 */
import { blankState, uploadFile, kindOf, anyLive, errMessage } from './import.js';
import { errorKind } from './states.js';

export function createImporter({ st, source, paint, h, win, reloadAccounts, accounts, hidden }) {
  const s = st.import = blankState();
  const aborts = new Map();                               // upload id → AbortController
  let timer = null, alive = true, painted = 0;
  const api = () => source.importer;

  const say = code => { s.message = code; paint(); };
  const safe = async fn => { try { return await fn(); } catch (e) { if (e && e.name === 'AbortError') return null; say(errMessage(e)); return null; } };
  const upsert = j => { const i = s.imports.findIndex(x => x.id === j.id); if (i < 0) s.imports.unshift(j); else s.imports[i] = j; };
  const fileBoxes = () => accounts().filter(a => a.kind === 'file');
  const done = new Set();                                 // finished imports whose new archive the account list already picked up
  const repaint = () => { s.fileBoxes = fileBoxes(); s.hidden = hidden(); paint(); };

  /** One quiet call: is «mail from a file» on at the server? It decides whether the settings menu offers the section. */
  async function probe() {
    try { await api().overview(); s.enabled = true; } catch { s.enabled = false; }
  }

  async function load() {
    if (!api()) { s.enabled = false; paint(); return; }
    s.loading = true; s.error = ''; s.message = ''; repaint();
    try {
      const d = await api().overview();
      s.enabled = true; s.limits = d.limits; s.imports = d.imports || [];
    } catch (e) {
      const k = errorKind(e);
      if (k === 'disabled' || (e && e.code === 'import.disabled')) s.enabled = false; else s.error = k;
    }
    s.loading = false; repaint(); schedule();
  }

  function schedule() {
    clearTimeout(timer);
    if (!alive || !anyLive(s.imports)) return;
    timer = setTimeout(async () => {
      for (const j of s.imports.filter(x => x.phase === 'planning' || x.phase === 'running')) {
        try { upsert(await api().get(j.id)); } catch { /* the next tick tries again */ }
      }
      const fresh = s.imports.filter(j => j.phase === 'done' && !done.has(j.id));
      if (fresh.length) { fresh.forEach(j => done.add(j.id)); try { await reloadAccounts(); } catch { /* the list refreshes on the next visit */ } }
      repaint(); schedule();
    }, 1500);
  }

  async function startUpload(file, existing) {
    s.message = '';
    const kind = kindOf(file.name);
    if (kind === 'pst') return say('pst_unsupported');
    if (!kind) return say('bad_type');
    if (s.limits && file.size > s.limits.max_bytes) return say('too_big');
    let job = existing;
    if (!job) {
      job = await safe(() => api().create(file.name, file.size));
      if (!job) return;
      upsert(job);
    } else if (file.size !== job.size) return say('wrong_file');
    const ctl = new AbortController();
    aborts.set(job.id, ctl);
    s.uploading[job.id] = { sent: job.received || 0 };
    repaint();
    try {
      const last = await uploadFile({ api: api(), file, job, signal: ctl.signal, chunk: (s.limits && s.limits.chunk_bytes) || undefined,
        onProgress: sent => { s.uploading[job.id] = { sent }; const t = Date.now(); if (t - painted > 250) { painted = t; paint(); } } });
      if (last) upsert(last);
    } catch (e) {
      if (!(e && e.name === 'AbortError')) say(errMessage(e));
    } finally {
      delete s.uploading[job.id]; aborts.delete(job.id);
      try { upsert(await api().get(job.id)); } catch { /* the list reloads on the next visit */ }
      repaint();
    }
  }

  async function act(kind, id) {
    const j = s.imports.find(x => x.id === id);
    if (!j) return;
    s.busy[id] = true; s.message = ''; paint();
    try {
      if (kind === 'plan') upsert(await safe(() => api().plan(id, { mailbox: s.form.mailbox || j.mailbox || null, include_junk: s.form.include_junk, keep_raw: s.form.keep_raw })) || j);
      else if (kind === 'start') {
        if (!win.confirm(h.t('mail.app.import.confirm_dialog'))) return;
        upsert(await safe(() => api().start(id, j.confirm_token, s.form.label)) || j);
      }
      else if (kind === 'cancel') upsert(await safe(() => api().cancel(id)) || j);
      else if (kind === 'abort') { const c = aborts.get(id); if (c) c.abort(); }
      else if (kind === 'discard') { if (await safe(() => api().discard(id))) s.imports = s.imports.filter(x => x.id !== id); }
    } finally { delete s.busy[id]; repaint(); schedule(); }
  }

  function click(el) {
    if (!el.dataset.import) return false;
    act(el.dataset.import, el.dataset.id);
    return true;
  }

  function change(t) {
    if (t.matches('[data-import-file]')) { const f = t.files && t.files[0]; t.value = ''; if (f) startUpload(f); return true; }
    if (t.dataset.importResume) {
      const f = t.files && t.files[0]; const j = s.imports.find(x => x.id === t.dataset.importResume); t.value = '';
      if (f && j) startUpload(f, j);
      return true;
    }
    if (t.dataset.importField) {
      const k = t.dataset.importField;
      s.form[k] = t.type === 'checkbox' ? t.checked : t.value;
      if (k === 'mailbox') paint();
      return true;
    }
    return false;
  }

  return { load, probe, click, change, destroy() { alive = false; clearTimeout(timer); aborts.forEach(c => c.abort()); } };
}
