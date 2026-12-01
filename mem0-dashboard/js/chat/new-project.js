// SPDX-License-Identifier: AGPL-3.0-only
/**
 * «Nuovo progetto» dialog and helpers (SPEC §112).
 *
 * Pure helpers: buildNewProjectBody, validateNewProject, defaultNameFromUrl, spaceChoices,
 * unlinkedConnections, doneView (SPEC §127).
 * Main entry: openNewProjectDialog({ spaceId, onDone, toast, t, escHtml, showTab, assist }).
 *
 * The dialog creates projects via POST /v1/code/projects with approval support.
 */

import { spaces as spaceList } from '../space-state.js';
import { mapsChoice, mapsGenerateBody } from '../work/model.js';

/**
 * SPEC §181 decision 9: «Crea anche la mappa» is offered for a fork in a work
 * space — a repository that already has code, cloned on the server. A new
 * repository from scratch or a local folder starts empty: nothing to map
 * yet (the Mappe tab makes it later).
 */
export function mapOffer(form) {
  const f = form || {};
  return f.kind === 'fork' && String(f.spaceId || '').startsWith('ws_');
}

/** The «Genera» body of the new project's map, or null when not asked. */
export function mapRequest(form, options, lang = 'it') {
  const f = form || {};
  if (!mapOffer(f) || !f.withMap) return null;
  return mapsGenerateBody(mapsChoice(options, lang, { model: f.mapModel, language: f.mapLanguage }));
}

/**
 * Maps a form object to the API body, dropping fields that don't apply to the kind.
 * Trims strings, omits empty optional ones.
 *
 * @param {object} form - {kind, name, spaceId, description, connectionId, repoOwner, private, license, gitignore, sourceUrl, gitInit, brainProject, openSession, task}
 * @returns {object} API body
 */
export function buildNewProjectBody(form) {
  const trimmedStr = (s) => {
    const t = s ? String(s).trim() : '';
    return t || undefined;
  };

  const body = {
    kind: form.kind,
    space_id: form.spaceId || undefined,
    description: trimmedStr(form.description),
    model: form.model || undefined,
  };

  if (form.kind === 'scratch') {
    body.name = trimmedStr(form.name);
    body.connection_id = form.connectionId || undefined;
    body.repo_owner = trimmedStr(form.repoOwner);
    body.private = form.private === false ? false : true;
    body.license = trimmedStr(form.license);
    body.gitignore = trimmedStr(form.gitignore);
  } else if (form.kind === 'fork') {
    body.name = trimmedStr(form.name);
    body.connection_id = form.connectionId || undefined;
    body.source_url = trimmedStr(form.sourceUrl);
  } else if (form.kind === 'local') {
    body.name = trimmedStr(form.name);
    body.git_init = form.gitInit === false ? false : true;
    body.brain_project = form.brainProject === false ? false : true;
  }

  if (form.openSession || form.task) {
    body.open_session = !!form.openSession;
    body.task = trimmedStr(form.task);
  }

  // Remove undefined values
  return Object.fromEntries(Object.entries(body).filter(([, v]) => v !== undefined));
}

/**
 * Validates a form. Returns an i18n error key or null.
 *
 * @param {object} form
 * @returns {string|null}
 */
export function validateNewProject(form) {
  const kind = form.kind;
  const name = form.name ? String(form.name).trim() : '';

  // Name validation for scratch/local
  if (kind === 'scratch' || kind === 'local') {
    if (!name) return 'tab.chat.code.err.project_name_required';
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/.test(name)) return 'tab.chat.code.err.project_name_invalid';
  }

  // Source URL required for fork
  if (kind === 'fork') {
    const url = form.sourceUrl ? String(form.sourceUrl).trim() : '';
    if (!url) return 'tab.chat.code.err.source_url_required';
  }

  // Connection required for scratch/fork
  if ((kind === 'scratch' || kind === 'fork') && !form.connectionId) {
    return 'tab.chat.code.err.connection_required';
  }

  // openSession with local requires gitInit
  if (form.openSession && kind === 'local' && !form.gitInit) {
    return 'tab.chat.code.err.session_needs_git';
  }

  return null;
}

/**
 * Extracts the repo name from a URL like https://github.com/owner/repo(.git).
 *
 * @param {string} url
 * @returns {string}
 */
export function defaultNameFromUrl(url) {
  if (!url) return '';
  const str = String(url).trim();
  // Remove trailing slashes first
  const trimmed = str.replace(/\/+$/, '');
  const match = trimmed.match(/\/([A-Za-z0-9._-]+?)(\.git)?$/);
  return match ? match[1] : '';
}

/**
 * The spaces a project can be created in: the personal one first, then the
 * active work spaces (from GET /v1/spaces). The «Dove» row shows only with 2+.
 *
 * @param {Array} spaces
 * @returns {Array<{id, kind, name}>}
 */
export function spaceChoices(spaces) {
  const rows = Array.isArray(spaces) ? spaces : [];
  const personal = rows.filter(s => s && s.kind === 'personal');
  const work = rows.filter(s => s && s.kind === 'work' && (s.status || 'active') === 'active');
  return [...personal, ...work].map(s => ({ id: s.id, kind: s.kind, name: s.name || '' }));
}

/**
 * Personal connections not usable in a work space: no connection of the space
 * (its own or linked, §54.7) with the same provider and login.
 *
 * @param {Array} personal - GET /v1/code/connections
 * @param {Array} spaceConns - GET /v1/code/connections?space_id=
 * @returns {Array}
 */
export function unlinkedConnections(personal, spaceConns) {
  const have = new Set((spaceConns || []).map(c => `${c.provider}|${String(c.login || '').toLowerCase()}`));
  return (personal || []).filter(c => !have.has(`${c.provider}|${String(c.login || '').toLowerCase()}`));
}

/**
 * What the «done» card shows from the server's answer (SPEC §126).
 *
 * @param {object} resp
 * @returns {{folder: string, projectUrl: string|null, sessionId: string|null, space: string}}
 */
export function doneView(resp) {
  const r = resp || {};
  return {
    folder: r.folder_path || r.folder || '',
    projectUrl: typeof r.project_url === 'string' && /^\/(?![/\\])/.test(r.project_url) ? r.project_url : null,
    sessionId: r.session_id || null,
    space: (r.space && r.space.name) || '',
  };
}

/**
 * Opens the «Nuovo progetto» dialog.
 *
 * @param {object} opts - {spaceId, onDone, toast, t, escHtml, showTab, assist, icons}
 */
export function openNewProjectDialog(opts) {
  const { spaceId, onDone, toast, escHtml, assist } = opts;
  const t = opts.t;
  if (!assist || !t) return;
  // the UI language (i18n.js sets it on <html>): the default language of a map
  const uiLang = document.documentElement.lang || 'it';

  const dialogId = 'new-project-dialog-' + Math.random().toString(36).slice(2, 10);
  const container = document.createElement('div');
  container.id = dialogId;
  container.className = 'modal-overlay';

  let state = {
    kind: 'scratch',
    name: '',
    spaceId: spaceId || '',
    description: '',
    connectionId: '',
    repoOwner: '',
    private: true,
    license: '',
    gitignore: '',
    sourceUrl: '',
    gitInit: true,
    brainProject: true,
    openSession: false,
    task: '',
    connections: [],
    unlinked: [],
    spaces: [],
    done: null,
    loading: true,
    error: '',
    submitting: false,
    approval: null,
    polling: false,
    pollingKey: null,
    withMap: false,
    mapModel: '',
    mapLanguage: '',
    mapOptions: null,
    mapOptionsFor: '',
    mapResult: '',
  };

  /** The space's map choices (its Claude model, the languages), once per space. */
  function loadMapOptions() {
    if (state.mapOptionsFor === state.spaceId) return;
    const sid = state.spaceId;
    state.mapOptionsFor = sid;
    state.mapOptions = null;
    assist(`/v1/app/spaces/${encodeURIComponent(sid)}/maps/options`, { spaceId: sid })
      .then(d => { if (state.spaceId === sid) { state.mapOptions = d; render(); } })
      .catch(() => { /* no maps here: the local choice only */ });
  }

  function mapHtml() {
    if (!mapOffer(state)) return '';
    loadMapOptions();
    let html = `<div class="form-group">
        <label class="set-check"><input type="checkbox" name="withMap" ${state.withMap ? 'checked' : ''}>
          ${escHtml(t('tab.chat.code.newproj.with_map'))}
        </label>`;
    if (state.withMap) {
      const ch = mapsChoice(state.mapOptions, uiLang, { model: state.mapModel, language: state.mapLanguage });
      const radio = (id, label, disabled) => `<label class="set-check"><input type="radio" name="mapModel" value="${escHtml(id)}"
          ${ch.model === id ? 'checked' : ''} ${disabled ? 'disabled' : ''}> ${escHtml(label)}</label>`;
      const cloudLabel = ch.cloud.label || t('tab.progetti.maps.choice.haiku');
      html += radio('local', t('tab.progetti.maps.choice.local'), false)
        + radio('cloud', cloudLabel, !ch.cloud.available);
      if (!ch.cloud.available) {
        html += `<div class="form-hint">${escHtml(t(`tab.progetti.maps.choice.cloud_${ch.cloud.reason === 'policy' ? 'policy' : 'no_key'}`))}</div>`;
      }
      html += `<div class="form-hint">${escHtml(ch.model === 'cloud' ? t('tab.progetti.maps.next_cloud', { model: cloudLabel })
        : t('tab.progetti.maps.next_local'))}</div>
        <label for="map-language">${escHtml(t('tab.progetti.maps.choice.language'))}</label>
        <select id="map-language" name="mapLanguage" class="search-input">${ch.languages.map(l =>
    `<option value="${escHtml(l)}" ${l === ch.language ? 'selected' : ''}>${escHtml(t(`tab.progetti.maps.lang.${l}`))}</option>`).join('')}</select>`;
    }
    return html + '</div>';
  }

  async function loadConnections() {
    try {
      const params = state.spaceId.startsWith('ws_')
        ? `?space_id=${encodeURIComponent(state.spaceId)}`
        : '';
      const resp = await assist(`/v1/code/connections${params}`, { space: false });
      state.connections = resp.connections || [];
      const firstConn = state.connections[0];
      if (firstConn) state.connectionId = firstConn.id;
      state.unlinked = [];
      if (params) {
        const mine = await assist('/v1/code/connections', { space: false }).catch(() => ({ connections: [] }));
        state.unlinked = unlinkedConnections(mine.connections || [], state.connections);
      }
    } catch (e) {
      state.error = e && e.message ? String(e.message) : t('tab.chat.code.err.connection_load_failed');
    }
  }

  async function loadData() {
    state.loading = true;
    state.error = '';
    render();
    try {
      const [spaces, def] = await Promise.all([
        // The spaces come from mem0-api (`/api/v1/spaces`, loaded at start by
        // spaces.js): brain-assist has no `/v1/spaces`, the call always 404ed.
        Promise.resolve({ spaces: spaceList() }),
        state.spaceId ? Promise.resolve(null)
          : assist('/v1/code/projects/space', { space: false }).catch(() => null),
      ]);
      state.spaces = spaceChoices(spaces.spaces || []);
      // the person's projects space (SPEC §126), not the personal one by default
      if (!state.spaceId) {
        const personal = state.spaces.find(s => s.kind === 'personal');
        state.spaceId = (def && def.space && def.space.id) || (personal && personal.id) || '';
      }
      await loadConnections();
    } catch (e) {
      state.error = e && e.message ? String(e.message) : t('tab.chat.loading');
    }
    state.loading = false;
    render();
  }

  function render() {
    const kindOptions = [
      { value: 'scratch', label: t('tab.chat.code.newproj.kind.scratch') },
      { value: 'fork', label: t('tab.chat.code.newproj.kind.fork') },
      { value: 'local', label: t('tab.chat.code.newproj.kind.local') },
    ];

    let bodyHtml = '';

    // Kind selector (segmented)
    bodyHtml += `<div class="form-group">
      <div class="segmented-choice">`;
    for (const opt of kindOptions) {
      bodyHtml += `<label class="segmented-label${state.kind === opt.value ? ' active' : ''}">
        <input type="radio" name="kind" value="${escHtml(opt.value)}" ${state.kind === opt.value ? 'checked' : ''}>
        ${escHtml(opt.label)}
      </label>`;
    }
    bodyHtml += `</div>
    </div>`;

    // Name field (for scratch/local; optional for fork)
    if (state.kind === 'scratch' || state.kind === 'local' || state.kind === 'fork') {
      const required = state.kind === 'scratch' || state.kind === 'local' ? ' required' : '';
      const placeholder = state.kind === 'scratch' || state.kind === 'local'
        ? t('tab.chat.code.newproj.name_placeholder')
        : t('tab.chat.code.newproj.name_placeholder_fork');
      bodyHtml += `<div class="form-group">
        <label for="name-input">${escHtml(t('tab.chat.code.newproj.name'))}</label>
        <input id="name-input" type="text" class="search-input" name="name"
          value="${escHtml(state.name)}" placeholder="${escHtml(placeholder)}"${state.kind === 'fork' ? '' : required}>
      </div>`;
    }

    // «Dove»: only with 2 or more spaces (SPEC §95.10)
    if (state.spaces.length > 1) {
      bodyHtml += `<div class="form-group">
        <label for="space-select">${escHtml(t('tab.chat.code.newproj.space_label'))}</label>
        <select id="space-select" name="spaceId" class="search-input">`;
      for (const space of state.spaces) {
        const label = space.kind === 'personal' ? t('tab.chat.code.newproj.space.personal') : (space.name || space.id);
        bodyHtml += `<option value="${escHtml(space.id)}" ${state.spaceId === space.id ? 'selected' : ''}>
          ${escHtml(label)}
        </option>`;
      }
      bodyHtml += `</select></div>`;
    }

    // Connection selector
    if (state.kind === 'scratch' || state.kind === 'fork') {
      bodyHtml += `<div class="form-group">
        <label for="conn-select">${escHtml(t('tab.chat.code.newproj.connection'))}</label>
        <select id="conn-select" name="connectionId" class="search-input" required>
          <option value="">${escHtml(t('tab.chat.code.newproj.connection_select'))}</option>`;
      for (const conn of state.connections) {
        bodyHtml += `<option value="${escHtml(conn.id)}" ${state.connectionId === conn.id ? 'selected' : ''}>
          ${escHtml(conn.label || conn.login || conn.provider)}
        </option>`;
      }
      bodyHtml += `</select></div>`;
      // a personal connection not linked to this work space: link it (a link, never a token copy, §54.7)
      const sp = state.spaces.find(s => s.id === state.spaceId);
      for (const c of state.unlinked) {
        const cname = c.label || c.login || c.provider;
        const sname = (sp && sp.name) || state.spaceId;
        bodyHtml += `<div class="form-group np-unlinked">
          <span>${escHtml(t('tab.chat.code.newproj.not_linked', { conn: cname, space: sname }))}</span>
          <button type="button" class="btn" data-action="link" data-cid="${escHtml(c.id)}">
            ${escHtml(t('tab.chat.code.newproj.link', { space: sname }))}</button>
        </div>`;
      }
    }

    // Description field
    bodyHtml += `<div class="form-group">
      <label for="desc-input">${escHtml(t('tab.chat.code.newproj.description'))}</label>
      <textarea id="desc-input" name="description" class="search-input"
        placeholder="${escHtml(t('tab.chat.code.newproj.description_placeholder'))}"
        maxlength="350">${escHtml(state.description)}</textarea>
    </div>`;

    // Scratch-specific options
    if (state.kind === 'scratch') {
      bodyHtml += `<div class="form-group">
        <label for="owner-input">${escHtml(t('tab.chat.code.newproj.owner'))}</label>
        <input id="owner-input" type="text" class="search-input" name="repoOwner"
          value="${escHtml(state.repoOwner)}" placeholder="${escHtml(t('tab.chat.code.newproj.owner_placeholder'))}">
      </div>`;
      bodyHtml += `<div class="form-group">
        <label class="set-check"><input type="checkbox" name="private" ${state.private ? 'checked' : ''}>
          ${escHtml(t('tab.chat.code.newproj.private'))}
        </label>
      </div>`;
      bodyHtml += `<div class="form-group">
        <label for="license-input">${escHtml(t('tab.chat.code.newproj.license'))}</label>
        <input id="license-input" type="text" class="search-input" name="license"
          value="${escHtml(state.license)}" placeholder="${escHtml(t('tab.chat.code.newproj.license_placeholder'))}">
      </div>`;
      bodyHtml += `<div class="form-group">
        <label for="gitignore-input">${escHtml(t('tab.chat.code.newproj.gitignore'))}</label>
        <input id="gitignore-input" type="text" class="search-input" name="gitignore"
          value="${escHtml(state.gitignore)}" placeholder="${escHtml(t('tab.chat.code.newproj.gitignore_placeholder'))}">
      </div>`;
    }

    // Fork: source URL
    if (state.kind === 'fork') {
      bodyHtml += `<div class="form-group">
        <label for="source-input">${escHtml(t('tab.chat.code.newproj.source_url'))}</label>
        <input id="source-input" type="url" class="search-input" name="sourceUrl"
          value="${escHtml(state.sourceUrl)}" placeholder="${escHtml(t('tab.chat.code.newproj.source_url_placeholder'))}" required>
      </div>`;
    }

    bodyHtml += mapHtml();

    // Local: git init and brain project
    if (state.kind === 'local') {
      bodyHtml += `<div class="form-group">
        <label class="set-check"><input type="checkbox" name="gitInit" ${state.gitInit ? 'checked' : ''}>
          ${escHtml(t('tab.chat.code.newproj.git_init'))}
        </label>
      </div>`;
      bodyHtml += `<div class="form-group">
        <label class="set-check"><input type="checkbox" name="brainProject" ${state.brainProject ? 'checked' : ''}>
          ${escHtml(t('tab.chat.code.newproj.brain_project'))}
        </label>
      </div>`;
    }

    // Open session (any space: the server opens it in the project's space, SPEC §126)
    {
      bodyHtml += `<div class="form-group">
        <label class="set-check"><input type="checkbox" name="openSession" ${state.openSession ? 'checked' : ''}>
          ${escHtml(t('tab.chat.code.newproj.open_session'))}
        </label>
      </div>`;
      if (state.openSession) {
        bodyHtml += `<div class="form-group">
          <label for="task-input">${escHtml(t('tab.chat.code.newproj.task'))}</label>
          <textarea id="task-input" name="task" class="search-input"
            placeholder="${escHtml(t('tab.chat.code.newproj.task_placeholder'))}"
            maxlength="20000">${escHtml(state.task)}</textarea>
        </div>`;
      }
    }

    // Approval card if pending
    if (state.approval) {
      bodyHtml += renderApprovalCard(state.approval);
    }

    // Error message
    if (state.error) {
      bodyHtml += `<div class="form-error">${escHtml(state.error)}</div>`;
    }

    // Modal wrapper
    const modal = `<div class="modal-dialog" role="dialog" aria-labelledby="new-project-title">
      <div class="modal-header">
        <h2 id="new-project-title">${escHtml(t('tab.chat.code.newproj.title'))}</h2>
        <button type="button" class="close-btn" aria-label="${escHtml(t('common.close'))}" data-action="cancel">×</button>
      </div>
      <form class="modal-body">${state.done ? renderDone(state.done) : bodyHtml}</form>
      <div class="modal-footer">${state.done ? `
        <button type="button" class="btn" data-action="done-close">${escHtml(t('common.close'))}</button>
        ${state.done.sessionId ? `<button type="button" class="btn btn-primary" data-action="done-session">
          ${escHtml(t('tab.chat.code.newproj.open_session_now'))}</button>` : ''}
      </div>
    </div>` : `
        <button type="button" class="btn" data-action="cancel">${escHtml(t('common.cancel'))}</button>
        <button type="button" class="btn btn-primary" data-action="submit" ${state.submitting || state.loading ? 'disabled' : ''}>
          ${state.submitting ? escHtml(t('tab.chat.loading')) : escHtml(t('tab.chat.code.newproj.create'))}
        </button>
      </div>
    </div>`}`;

    container.innerHTML = modal;
    document.body.appendChild(container);
    bindEvents();
  }

  function renderDone(v) {
    let html = `<div class="np-done" role="status">
      <div class="np-done-title">${escHtml(t('tab.chat.code.newproj.created', { name: state.doneName || '' }))}</div>`;
    if (v.space) html += `<div class="np-done-row">${escHtml(t('tab.chat.code.newproj.where', { space: v.space }))}</div>`;
    if (v.folder) {
      html += `<div class="np-done-row"><span>${escHtml(t('tab.chat.code.newproj.folder'))}</span>
        <code>${escHtml(v.folder)}</code>
        <button type="button" class="btn" data-action="copy-folder">${escHtml(t('tab.chat.code.newproj.copy'))}</button></div>`;
    }
    if (v.projectUrl) {
      html += `<div class="np-done-row"><a class="btn" href="${escHtml(v.projectUrl)}">${escHtml(t('tab.chat.code.newproj.open_work'))}</a></div>`;
    }
    if (state.mapResult) html += `<div class="np-done-row">${escHtml(state.mapResult)}</div>`;
    return html + '</div>';
  }

  function renderApprovalCard(approval) {
    // the buttons only for a client allowed to approve (the card carries the nonce); else the phone
    const actionsHtml = approval.can_approve && approval.nonce
      ? `<div class="approval-actions">
        <button type="button" class="btn btn-success" data-action="approve">${escHtml(t('tab.chat.code.approve'))}</button>
        <button type="button" class="btn" data-action="deny">${escHtml(t('tab.chat.code.deny'))}</button>
      </div>`
      : `<div class="approval-body">${escHtml(t('tab.chat.code.newproj.approve_on_phone'))}</div>`;
    return `<div class="approval-card" role="alert">
      <div class="approval-title">${escHtml(approval.title || t('tab.chat.code.approval_required'))}</div>
      <div class="approval-body">${escHtml(approval.body || '')}</div>
      ${actionsHtml}
    </div>`;
  }

  function bindEvents() {
    const dialog = container.querySelector('.modal-dialog');
    const form = dialog.querySelector('form');

    // Form input changes
    form.addEventListener('change', (e) => {
      const { name, value, type, checked } = e.target;
      if (name === 'kind') {
        state.kind = value;
        if (value === 'fork') state.name = defaultNameFromUrl(state.sourceUrl);
      } else if (name === 'spaceId') {
        state.spaceId = value;
        state.connectionId = '';
        loadConnections().then(render);
      } else if (type === 'checkbox') {
        state[name] = checked;
      } else if (name) {
        state[name] = value;
      }
      render();
    });

    form.addEventListener('input', (e) => {
      const { name, value, type } = e.target;
      if (name === 'sourceUrl') {
        state.sourceUrl = value;
        if (!state.name) state.name = defaultNameFromUrl(value);
      } else if (type !== 'checkbox' && name) {
        state[name] = value;
      }
    });

    // Button actions
    dialog.addEventListener('click', async (e) => {
      const action = e.target.dataset.action;
      if (action === 'cancel' && state.done) {
        const out = state.doneResp;
        close();
        if (onDone) onDone({ ...out, session_id: null });
      } else if (action === 'cancel') {
        close();
      } else if (action === 'submit') {
        await handleSubmit();
      } else if (action === 'approve') {
        await handleApprove();
      } else if (action === 'deny') {
        await handleDeny();
      } else if (action === 'link') {
        await handleLink(e.target.dataset.cid);
      } else if (action === 'copy-folder') {
        try { await navigator.clipboard.writeText(state.done.folder); toast(t('tab.chat.code.newproj.copied')); }
        catch { /* no clipboard: the path stays visible */ }
      } else if (action === 'done-close') {
        const out = state.doneResp;
        close();
        if (onDone) onDone({ ...out, session_id: null });
      } else if (action === 'done-session') {
        const out = state.doneResp;
        close();
        if (onDone) onDone(out);
      }
    });
  }

  async function handleSubmit() {
    const err = validateNewProject(state);
    if (err) {
      state.error = t(err);
      render();
      return;
    }

    state.submitting = true;
    state.error = '';
    render();

    try {
      const body = buildNewProjectBody(state);
      const resp = await assist('/v1/code/projects', { body, space: false });

      if (resp.status === 'approval_pending' && resp.approval) {
        state.approval = resp.approval;
        state.pollingKey = resp.key;
        state.submitting = false;
        render();
        // Start polling
        pollForCompletion();
      } else if (resp.status === 'done') {
        await finish(resp);
      } else if (resp.status === 'running') {
        state.pollingKey = resp.key;
        pollForCompletion();
      } else {
        state.error = t('tab.chat.code.err.unexpected_status');
        state.submitting = false;
        render();
      }
    } catch (e) {
      state.error = e && e.message ? String(e.message) : t('tab.chat.code.err.create_failed');
      state.submitting = false;
      render();
    }
  }

  /** «Collega a <spazio>»: link a personal connection to the work space (SPEC §54.7), then reload. */
  async function handleLink(cid) {
    if (!cid) return;
    try {
      await assist(`/v1/code/connections/${encodeURIComponent(cid)}/spaces`,
        { method: 'POST', body: { space_id: state.spaceId }, space: false });
      state.connectionId = '';
      await loadConnections();
    } catch (e) {
      state.error = e && e.message ? String(e.message) : t('tab.chat.code.err.connection_load_failed');
    }
    render();
  }

  /** Done: the same body once more opens the first session (the server never duplicates). */
  async function finish(resp) {
    let out = resp;
    if (state.openSession && !out.session_id) {
      try {
        out = await assist('/v1/code/projects', { body: buildNewProjectBody(state), space: false });
      } catch (e) {
        state.error = e && e.message ? String(e.message) : t('tab.chat.code.err.create_failed');
        state.submitting = false;
        render();
        return;
      }
    }
    // «Crea anche la mappa» (SPEC §181): queued from the person's own client, like «Genera»
    const mapBody = mapRequest(state, state.mapOptions, uiLang);
    if (mapBody && out.project_id && out.space_id) {
      try {
        await assist(`/v1/app/spaces/${encodeURIComponent(out.space_id)}/projects/${encodeURIComponent(out.project_id)}/maps/generate`,
          { body: mapBody, spaceId: out.space_id });
        state.mapResult = t('tab.chat.code.newproj.map_queued');
      } catch (e) {
        state.mapResult = t('tab.chat.code.newproj.map_failed', { message: e && e.message ? String(e.message) : '' });
      }
    }
    // the card: where it went, the folder, ERI Work and the session (SPEC §127)
    state.done = doneView(out);
    state.doneResp = out;
    state.doneName = out.name || '';
    state.submitting = false;
    state.approval = null;
    render();
  }

  async function handleApprove() {
    if (!state.approval || !state.approval.id) return;
    state.submitting = true;
    render();
    try {
      const nonce = state.approval.nonce || '';
      await assist(`/v1/app/approvals/${encodeURIComponent(state.approval.id)}`,
        { method: 'POST', body: { decision: 'approve', nonce }, space: false });
      // Start polling
      state.pollingKey = state.pollingKey || '';
      pollForCompletion();
    } catch (e) {
      state.error = e && e.message ? String(e.message) : t('tab.chat.code.err.approval_failed');
      state.submitting = false;
      render();
    }
  }

  async function handleDeny() {
    if (!state.approval || !state.approval.id) return;
    state.submitting = true;
    render();
    try {
      const nonce = state.approval.nonce || '';
      await assist(`/v1/app/approvals/${encodeURIComponent(state.approval.id)}`,
        { method: 'POST', body: { decision: 'deny', nonce }, space: false });
      close();
      toast(t('tab.chat.code.newproj.denied'));
    } catch (e) {
      state.error = e && e.message ? String(e.message) : t('tab.chat.code.err.approval_failed');
      state.submitting = false;
      render();
    }
  }

  async function pollForCompletion() {
    if (!state.pollingKey) return;
    state.polling = true;
    const startTime = Date.now();
    const maxWait = 5 * 60 * 1000; // 5 minutes

    const poll = async () => {
      if (!state.polling) return;
      if (Date.now() - startTime > maxWait) {
        state.error = t('tab.chat.code.err.approval_timeout');
        state.polling = false;
        render();
        return;
      }

      try {
        const resp = await assist(`/v1/code/projects/new/${encodeURIComponent(state.pollingKey)}`,
          { space: false });

        if (resp.status === 'done') {
          state.polling = false;
          await finish(resp);
        } else if (resp.status === 'error' || resp.status === 'denied') {
          state.polling = false;
          state.approval = null;
          state.submitting = false;
          state.error = resp.status === 'denied' ? t('tab.chat.code.newproj.denied')
            : (resp.error ? String(resp.error) : t('tab.chat.code.err.project_failed'));
          render();
        } else {
          // Still running, poll again in 2 seconds
          setTimeout(poll, 2000);
        }
      } catch (e) {
        state.polling = false;
        state.error = e && e.message ? String(e.message) : t('tab.chat.code.err.poll_failed');
        render();
      }
    };

    poll();
  }

  function close() {
    state.polling = false;
    if (container.isConnected) {
      container.remove();
    }
  }

  // Initial load
  loadData();
}
