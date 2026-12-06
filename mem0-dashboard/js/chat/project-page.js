// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The page of a project / chat folder in the web chat, built as the Android and iOS one (ERI Chat, shared
 * Compose code): large title with a ⋮ menu, the default-agent chip, the Context and Custom-instructions cards
 * side by side, the Memory and Artifacts rows, then the chats and a «+» for a new chat.
 *
 * The custom instructions and the project's memory are edited in place from here (a dialog each). The desktop
 * apps load this same page (they are a shell around `chat.html`), so nothing else changes for them.
 */
import { t } from '../i18n.js';
import { escHtml, toast, modal } from '../ui.js';

import { INSTRUCTIONS_MAX, memoriesOf, filterProjects, splitPinned } from './project-page-model.js';
export { INSTRUCTIONS_MAX, memoriesOf, filterProjects, splitPinned };

/**
 * Extension point of the ⋮ menu. A feature that adds an entry (the future «Share») pushes
 * `{ label: string | (() => string), run: project => void }` (the shape of shared-folders-ui.shareMenuEntry) here and needs no change to the page itself.
 */
export const menuExtras = [];

const firstLine = s => String(s || '').split('\n').find(x => x.trim()) || '';

/** ⋮ menu: «Edit», «Move» and «Delete» reuse the page's existing handlers (data-project-edit / data-project-move). */
export function menuHtml(p, { moveFrom, canDelete, extras = [] }) {
  const items = [];
  if (!p.system) items.push(`<button type="button" role="menuitem" data-project-edit="${escHtml(p.id)}">${escHtml(t('tab.chat.project.edit'))}</button>`);
  if (moveFrom) items.push(`<button type="button" role="menuitem" data-project-move="${escHtml(p.id)}">${escHtml(t('tab.sistema.spazi.move.action'))}</button>`);
  if (!p.system) items.push(`<button type="button" role="menuitem" data-pp-pin>${escHtml(t(p.pinned ? 'tab.chat.project.page_unpin' : 'tab.chat.project.page_pin'))}</button>`);
  menuExtras.concat(extras).forEach((e, i) => items.push(`<button type="button" role="menuitem" data-pp-extra="${Number(i)}">${escHtml(typeof e.label === 'function' ? e.label() : e.label)}</button>`));
  if (canDelete) items.push(`<button type="button" role="menuitem" class="pp-danger" data-pp-delete>${escHtml(t('tab.chat.project.delete'))}</button>`);
  if (!items.length) return '';
  const itemsHtml = items.join('');
  return `<div class="pp-menu"><button type="button" class="btn chat-page-btn pp-menu-btn" data-pp-menu aria-haspopup="menu" aria-expanded="false"
      aria-label="${escHtml(t('tab.chat.project.page_menu'))}">⋮</button>
    <div class="pp-menu-list" role="menu" hidden>${itemsHtml}</div></div>`;
}

/** The body above the chat list. [agentHtml] is the chip's avatar + name (already escaped). */
/**
 * The visibility chip under the title. Chat projects are «Private» (or «Shared with <owner>» in a shared account's);
 * the same chip for a project with a Work space (one page for every project). The hook for folder sharing: pass `visibilityLabel` to override the text.
 */
export function visibilityOf(p, override) {
  if (override) return override;
  return p.shared && p.owner ? t('tab.chat.project.page_shared_with', { name: p.owner }) : t('tab.chat.project.page_private');
}

export function bodyHtml(p, { agentHtml, memory, visibilityLabel, visibilityHtml, styleHtml = '' }) {
  const visibility = visibilityHtml ? '' : visibilityOf(p, visibilityLabel);
  const styleChipHtml = styleHtml ? `<button type="button" class="chat-agent-badge pp-chip" data-pp-style>${styleHtml}</button>` : '';
  const folders = (p.knowledge_folders || []).length;
  return `<button type="button" class="btn chat-back" data-act="projects">← ${escHtml(t('tab.chat.nav.projects'))}</button>
    <div class="pp-head">
      ${p.description ? `<p class="pp-desc">${escHtml(p.description)}</p>` : ''}
      ${visibilityHtml || ''}${visibility ? `<span class="chat-tag pp-visibility" data-pp-visibility>${escHtml(visibility)}</span>` : ''}
      <button type="button" class="chat-agent-badge pp-chip" data-pp-agent>${agentHtml}</button>
      ${styleChipHtml}</div>
    <div class="pp-cards">
      <div class="pp-card pp-card--context"><h3>${escHtml(t('tab.chat.project.page_context'))}</h3>
        <p class="chat-muted">${escHtml(folders ? t('tab.chat.project.page_folders', { n: String(folders) }) : t('tab.chat.project.page_context_empty'))}</p>
        ${p.system ? '' : `<section class="pf-files pf-panel" data-pf-panel aria-label="${escHtml(t('tab.chat.pf.panel_title'))}"></section>`}</div>
      <button type="button" class="pp-card pp-card--instructions" data-pp-instructions>
        <h3>${escHtml(t('tab.chat.project.page_instructions'))}</h3>
        <p class="${p.instructions ? '' : 'chat-muted'}">${escHtml(p.instructions || t('tab.chat.project.page_instructions_empty'))}</p></button></div>
    ${memory ? `<button type="button" class="pp-row" data-pp-memory><span><strong data-pp-mem-title>${escHtml(t('tab.chat.project.page_memory'))}</strong>
        <small class="chat-muted" data-pp-mem-line>…</small></span><span aria-hidden="true">›</span></button>` : ''}
    <button type="button" class="pp-row" data-pp-artifacts><span><strong data-pp-art-title>${escHtml(t('tab.chat.project.page_artifacts'))}</strong></span><span aria-hidden="true">›</span></button>
    <div data-pp-hub></div>
    ${p.brain_project_id && !p.system ? `<section class="pp-card pp-tasks" aria-label="${escHtml(t('tab.progetti.tasks_title'))}"><h3>${escHtml(t('tab.progetti.tasks_title'))}</h3><div data-pp-tasks></div></section>` : ''}
    ${p.brain_project_id && !p.system ? `<details class="pp-card pp-mail" data-pp-mail><summary>${escHtml(t('tab.sistema.mailprof.title'))}</summary><div data-pp-mail-box></div></details>` : ''}
    <h3 class="pp-section">${escHtml(t('tab.chat.project.page_chats'))}</h3>`;
}

export function fabHtml(p) {
  return `<button type="button" class="pp-fab" data-new-in="${escHtml(p.id)}" aria-label="${escHtml(t('tab.chat.new'))}">+</button>`;
}

const close = bk => bk.remove();

function sheet(title, innerHtml) {
  const bk = modal(`<h2>${escHtml(title)}</h2>${innerHtml}`);
  bk.classList.add('pp-sheet');
  return bk;
}

/**
 * Wires the page. [h] = `{ assist, api, userId, project, onSaved(saved), onDelete(p), agents, assistantName, openArtifact(id, ver, conv), memory }`.
 */
export function mount(el, p, h) {
  const q = s => el.querySelector(s);
  const patch = async body => {
    const saved = await h.assist(`/v1/history/projects/${encodeURIComponent(p.id)}`, { method: 'PATCH', body });
    h.onSaved(saved);
    return saved;
  };
  // SPEC §809.3: «Wiki · N» / «Brain» rows of the same project (counted as the caller); only a project that already has its
  // first-class id shows them — a plain chat folder gets one only when the person links something to it.
  if (p.brain_project_id) import('../wiki/hub-rows.js').then(m => m.mountRows(q('[data-pp-hub]'), p.brain_project_id)).catch(() => {});
  // the project's own tasks (mine, personal): the same card as the Work project home
  if (p.brain_project_id && !p.system) import('../work/project-tasks.js').then(m => m.mount(q('[data-pp-tasks]'), p.brain_project_id, h.userId)).catch(() => {});
  // SPEC §845: the mail profiles of THIS project (opened on demand; the server answers 403 to anyone but an owner)
  q('[data-pp-mail]')?.addEventListener('toggle', ev => {
    if (ev.target.open && !ev.target.dataset.loaded) {
      ev.target.dataset.loaded = '1';
      import('../settings/mail-profiles.js').then(m => m.renderMailProfiles(q('[data-pp-mail-box]'), { projectId: p.brain_project_id })).catch(() => {});
    }
  });
  const fail = e => toast(h.errorText ? h.errorText(e) : t('tab.chat.project.page_failed'));

  // ⋮ menu
  const mbtn = q('[data-pp-menu]'), mlist = q('.pp-menu-list');
  if (mbtn && mlist) {
    const setOpen = on => { mlist.hidden = !on; mbtn.setAttribute('aria-expanded', String(on)); };
    mbtn.addEventListener('click', e => { e.stopPropagation(); setOpen(mlist.hidden); });
    mlist.addEventListener('click', () => setOpen(false));
    document.addEventListener('click', () => { if (el.isConnected) setOpen(false); }, { once: true });
    mlist.querySelectorAll('[data-pp-extra]').forEach(b => b.addEventListener('click', () => menuExtras.concat(h.extras || [])[Number(b.dataset.ppExtra)]?.run(p)));
    q('[data-pp-delete]')?.addEventListener('click', () => h.onDelete(p));
    q('[data-pp-pin]')?.addEventListener('click', async () => { try { await patch({ pinned: !p.pinned }); } catch (e) { fail(e); } });
  }

  // custom instructions: edited in place
  q('[data-pp-instructions]')?.addEventListener('click', () => {
    const readOnly = !!p.managed || !!p.system;
    const bk = sheet(t('tab.chat.project.page_instructions'), `
      <textarea class="pp-textarea" rows="14" maxlength="${Number(INSTRUCTIONS_MAX)}"${readOnly ? ' readonly' : ''}
        placeholder="${escHtml(t('tab.chat.project.page_instructions_empty'))}">${escHtml(p.instructions || '')}</textarea>
      <div class="chat-form-actions"><small class="chat-muted" data-count></small><span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        ${readOnly ? '' : `<button type="button" class="btn btn--primary" data-save>${escHtml(t('common.save'))}</button>`}</div>`);
    const ta = bk.querySelector('textarea'), cnt = bk.querySelector('[data-count]');
    const upd = () => { cnt.textContent = t('tab.chat.project.page_chars', { n: String(ta.value.length), max: String(INSTRUCTIONS_MAX) }); };
    ta.addEventListener('input', upd); upd(); ta.focus();
    bk.querySelector('[data-close]').onclick = () => close(bk);
    const save = bk.querySelector('[data-save]');
    if (save) save.onclick = async () => {
      try { await patch({ instructions: ta.value.trim() }); close(bk); } catch (e) { fail(e); }
    };
  });

  // default agent chip
  q('[data-pp-agent]')?.addEventListener('click', () => {
    if (p.system) return;
    const opts = [`<option value="">${escHtml(h.assistantName)}</option>`].concat((h.agents || []).map(a =>
      `<option value="${escHtml(a.id)}"${a.id === p.default_agent_id ? ' selected' : ''}>${escHtml(a.name)}</option>`));
    const optsHtml = opts.join('');
    const bk = sheet(t('tab.chat.project.default_agent'), `
      <select class="pp-select">${optsHtml}</select>
      <small class="chat-muted">${escHtml(t('tab.chat.project.default_agent_hint'))}</small>
      <div class="chat-form-actions"><span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-save>${escHtml(t('common.save'))}</button></div>`);
    bk.querySelector('[data-close]').onclick = () => close(bk);
    bk.querySelector('[data-save]').onclick = async () => {
      try { await patch({ default_agent_id: bk.querySelector('select').value || null }); close(bk); } catch (e) { fail(e); }
    };
  });

  // SPEC §842: the Style stop new chats of the project start at (the stops are the server's, none = the model's own)
  q('[data-pp-style]')?.addEventListener('click', () => {
    if (p.system || !h.style) return;
    const opts = [`<option value="">${escHtml(t('tab.chat.project.default_style_none'))}</option>`].concat(h.style.options.map(o =>
      `<option value="${escHtml(String(o))}"${o === p.default_style ? ' selected' : ''}>${escHtml(h.styleText(o))}</option>`));
    const optsHtml = opts.join('');
    const bk = sheet(t('tab.chat.project.default_style'), `
      <select class="pp-select">${optsHtml}</select>
      <small class="chat-muted">${escHtml(t('tab.chat.project.default_style_hint'))}</small>
      <div class="chat-form-actions"><span class="chat-grow"></span>
        <button type="button" class="btn" data-close>${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn--primary" data-save>${escHtml(t('common.save'))}</button></div>`);
    bk.querySelector('[data-close]').onclick = () => close(bk);
    bk.querySelector('[data-save]').onclick = async () => {
      const v = bk.querySelector('select').value;
      try { await patch({ default_style: v === '' ? null : Number(v) }); close(bk); } catch (e) { fail(e); }
    };
  });

  // memory: how many and the first line; the sheet edits and forgets
  let mems = null;
  if (h.memory && q('[data-pp-memory]')) {
    const line = q('[data-pp-mem-line]');
    const paint = () => {
      q('[data-pp-mem-title]').textContent = mems && mems.length
        ? t('tab.chat.project.page_memory_count', { n: String(mems.length) }) : t('tab.chat.project.page_memory');
      line.textContent = !mems ? '…' : mems.length ? firstLine(mems[0].memory) : t('tab.chat.project.page_memory_empty');
    };
    h.api(`/v1/memories/?user_id=${encodeURIComponent(h.userId)}`).then(r => {
      const all = (r.results || r || []).filter(m => !['coding_session', 'journal'].includes(m.metadata?.type));
      mems = memoriesOf(p, all); paint();
    })
      .catch(() => { line.textContent = t('tab.chat.project.page_failed'); });
    q('[data-pp-memory]').addEventListener('click', () => {
      const bk = sheet(t('tab.chat.project.page_memory'), '<div class="pp-list"></div>');
      const list = bk.querySelector('.pp-list');
      const draw = () => {
        list.innerHTML = !mems || !mems.length
          ? `<p class="chat-muted">${escHtml(t('tab.chat.project.page_memory_empty'))}</p>`
          : mems.map(m => `<div class="pp-mem" data-id="${escHtml(m.id)}"><button type="button" class="pp-mem-text" data-edit>${escHtml(m.memory)}</button>
              <button type="button" class="btn" data-forget aria-label="${escHtml(t('tab.chat.project.page_memory_forget'))}">✕</button></div>`).join('');
        paint();
      };
      list.addEventListener('click', async e => {
        const row = e.target.closest('.pp-mem'); if (!row) return;
        const m = mems.find(x => String(x.id) === row.dataset.id); if (!m) return;
        if (e.target.closest('[data-forget]')) {
          if (!confirm(t('tab.chat.project.page_memory_forget'))) return;
          try {
            await h.api(`/v1/memories/${encodeURIComponent(m.id)}`, { method: 'DELETE', archive: h.userId });
            mems = mems.filter(x => x !== m); draw();
          } catch (err) { fail(err); }
        } else if (e.target.closest('[data-edit]')) {
          row.innerHTML = `<textarea class="pp-textarea" rows="3">${escHtml(m.memory)}</textarea>
            <button type="button" class="btn btn--primary" data-ok>${escHtml(t('common.save'))}</button>
            <button type="button" class="btn" data-no>${escHtml(t('common.cancel'))}</button>`;
          row.querySelector('[data-no]').onclick = draw;
          row.querySelector('[data-ok]').onclick = async () => {
            const text = row.querySelector('textarea').value.trim(); if (!text) return;
            try {
              await h.api(`/v1/memories/${encodeURIComponent(m.id)}`, { method: 'PATCH', body: { memory: text, confirm: true }, archive: h.userId });
              m.memory = text; draw();
            } catch (err) { fail(err); }
          };
        }
      });
      draw();
    });
  }

  // artifacts of the project's chats (server filter `project_id`)
  let arts = null;
  const artRow = q('[data-pp-artifacts]');
  h.assist(`/v1/artifacts?project_id=${encodeURIComponent(p.id)}&limit=50`).then(r => {
    arts = r.results || [];
    q('[data-pp-art-title]').textContent = t('tab.chat.project.page_artifacts_count', { n: String(arts.length) });
  }).catch(() => { arts = []; });
  artRow?.addEventListener('click', () => {
    const bk = sheet(t('tab.chat.project.page_artifacts'), '<div class="pp-list"></div>');
    const list = bk.querySelector('.pp-list');
    if (!arts || !arts.length) { list.innerHTML = `<p class="chat-muted">${escHtml(t('tab.chat.project.page_artifacts_none'))}</p>`; return; }
    list.innerHTML = arts.map((a, i) => `<button type="button" class="pp-row" data-i="${Number(i)}"><span><strong>${escHtml(a.title || a.type)}</strong>
        <small class="chat-muted">${escHtml([a.type, a.conversation_title].filter(Boolean).join(' · '))}</small></span><span aria-hidden="true">›</span></button>`).join('');
    list.addEventListener('click', e => {
      const b = e.target.closest('[data-i]'); if (!b) return;
      const a = arts[Number(b.dataset.i)]; close(bk);
      h.openArtifact(a.id, Number(a.latest_version || 1), a.conversation_id);
    });
  });
}
