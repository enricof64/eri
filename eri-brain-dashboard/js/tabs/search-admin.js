// SPDX-License-Identifier: MPL-2.0
/**
 * Impostazioni → Ricerca web: policy, order and routing, caps and spend, cache TTL per profile, the clients' tokens and limits,
 * usage, and the version history with rollback. Data and writes go through brain-assist (/assist/v1/app/search-admin/*), which
 * forwards to the gateway's admin API with a token this page never sees. A key is shown as «configured» or «missing»; the page
 * only lets the administrator pick the NAME of the secret.
 */
import { assist } from '../chat/client.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { POLICIES, TYPES, PROFILES, providerRows, buildOverlay, formFromState, stateTone, usedOf, errorText }
  from './search-admin-model.js';

const k = (key, p) => t(`tab.sistema.search.${key}`, p);

// `field` builds one input from escaped parts (the name `field` is a markup helper for ui-lint)
const field = (kind, name, v, o = {}) => (kind === 'num'
  ? `<input type="number" min="0" step="any" data-f="${escHtml(name)}" value="${escHtml(String(v ?? ''))}" max="${escHtml(String(o.max ?? ''))}" placeholder="${escHtml(o.ph || '')}">`
  : `<input type="text" data-f="${escHtml(name)}" value="${escHtml(String(v ?? ''))}" placeholder="${escHtml(o.ph || '')}" autocomplete="off" spellcheck="false">`);

export async function renderSearchAdmin(body) {
  body.innerHTML = `<div class="settings-note">${escHtml(k('loading'))}</div>`;
  let state, usage, versions, tokens;
  try {
    [state, usage, versions, tokens] = await Promise.all([assist('/v1/app/search-admin/state', { space: false }), assist('/v1/app/search-admin/usage', { space: false }), assist('/v1/app/search-admin/config/versions', { space: false }), assist('/v1/app/search-admin/tokens', { space: false })]);
  } catch (e) {
    body.innerHTML = `<div class="settings-section"><div class="settings-title">${escHtml(k('title'))}</div>
      <div class="settings-note">${escHtml(e?.status === 503 ? k('not_configured') : k('unavailable'))}</div></div>`;
    return;
  }
  const form = formFromState(state);
  draw(body, state, usage, versions, tokens, form);
}

function draw(body, state, usage, versions, tokens, form) {
  const rows = providerRows(state);
  const used = new Map((usage.providers || []).map(p => [p.provider, p]));
  const provHtml = rows.map(r => {
    const u = used.get(r.name);
    return `<tr data-prov="${escHtml(r.name)}">
      <td><label><input type="checkbox" data-f="p.${escHtml(r.name)}.enabled" ${r.enabled ? 'checked' : ''}> <b>${escHtml(r.name)}</b></label>
        <div class="settings-dim">${escHtml(r.cls ? k('class.' + r.cls) : '')}</div></td>
      <td>${r.hasKeySlot
        ? `${field('txt', `p.${r.name}.keyEnv`, r.keyEnv)} <span class="badge ${r.keyConfigured ? 'ok' : 'bad'}">${escHtml(k(r.keyConfigured ? 'key.configured' : 'key.missing'))}</span>`
        : `<span class="settings-dim">${escHtml(k('key.none'))}</span>`}</td>
      <td>${field('num', `p.${r.name}.daily`, r.daily)}<div class="settings-dim">${escHtml(u ? usedOf(u.day.used, u.day.cap) : '')}</div></td>
      <td>${field('num', `p.${r.name}.monthly`, r.monthly)}<div class="settings-dim">${escHtml(u ? usedOf(u.month.used, u.month.cap) : '')}</div></td>
      <td>${field('num', `p.${r.name}.cost`, r.cost)}</td>
      <td><input type="checkbox" data-f="p.${escHtml(r.name)}.allowOver" ${r.allowOver ? 'checked' : ''} title="${escHtml(k('over_hint'))}"></td>
      <td>${u ? `<span class="badge ${stateTone(u.state)}">${escHtml(u.state)}</span>` : ''}</td></tr>`;
  }).join('');
  const profHtml = PROFILES.map(n => {
    const p = form.profiles[n] || { ttl: '', count: '', order: '' };
    return `<tr><td><b>${escHtml(n)}</b></td><td>${field('num', `pr.${n}.ttl`, p.ttl)}</td><td>${field('num', `pr.${n}.count`, p.count)}</td><td>${field('txt', `pr.${n}.order`, p.order, { ph: k('order_ph') })}</td></tr>`;
  }).join('');
  const typeHtml = TYPES.map(n => `<tr><td><b>${escHtml(k('type.' + n))}</b></td><td>${field('txt', `t.${n}`, form.types[n], { ph: k('order_ph') })}</td></tr>`).join('');
  const hit = usage.cache ? Math.round((usage.cache.hit_rate || 0) * 100) : 0;
  const tokHtml = (tokens.tokens || []).map(x => `<tr><td>${escHtml(x.name)} ${x.revoked ? `<span class="badge bad">${escHtml(k('revoked'))}</span>` : ''}</td>
      <td>${escHtml(String(x.rate_per_min ?? k('default')))}</td><td>${escHtml(String(x.monthly_budget ?? k('default')))}</td><td>${escHtml(String(x.quota_calls_this_month))}</td>
      <td>${x.revoked ? '' : `<button type="button" class="btn small" data-act="revoke" data-name="${escHtml(x.name)}">${escHtml(k('revoke'))}</button>`}</td></tr>`).join('');
  const verHtml = (versions.versions || []).map(v => `<tr><td>#${Number(v.id)}${v.id === versions.active ? ` <span class="badge ok">${escHtml(k('active'))}</span>` : ''}</td>
      <td>${escHtml(v.created)}</td><td>${escHtml(v.note || '')}</td>
      <td>${v.id === versions.active ? '' : `<button type="button" class="btn small" data-act="rollback" data-id="${Number(v.id)}">${escHtml(k('rollback'))}</button>`}</td></tr>`).join('');
  const errHtml = state.config_error ? `<div class="settings-note settings-warn">${escHtml(k('config_error'))} ${escHtml(state.config_error)}</div>` : '';

  body.innerHTML = `<div class="settings-section"><div class="settings-title">${escHtml(k('title'))}</div>
    <div class="settings-note">${escHtml(k('intro'))}</div>${errHtml}
    <div class="settings-note settings-dim">${escHtml(k('version', { n: state.config_version }))} · ${escHtml(k('cache_hit', { pct: hit }))} · ${escHtml(k('spent', { spent: usage.budget?.spent ?? 0, ceiling: usage.budget?.ceiling ?? 0 }))}</div></div>
    <div class="settings-section"><div class="settings-title">${escHtml(k('routing'))}</div>
      <label>${escHtml(k('policy'))} <select data-f="policy">${POLICIES.map(p => `<option value="${p}" ${p === form.policy ? 'selected' : ''}>${escHtml(k('policy.' + p))}</option>`).join('')}</select></label>
      <div class="settings-note settings-dim">${escHtml(k('policy_note'))}</div>
      <label>${escHtml(k('min_engines'))} ${field('num', 'minEngines', form.minEngines)}</label>
      <table class="settings-table"><thead><tr><th>${escHtml(k('type'))}</th><th>${escHtml(k('order'))}</th></tr></thead><tbody>${typeHtml}</tbody></table>
      <div class="settings-note settings-dim">${escHtml(k('type_note'))}</div>
      <details><summary>${escHtml(k('words'))}</summary>
        ${['news', 'code', 'local', 'lookup'].map(w => `<label>${escHtml(k('words.' + w))} ${field('txt', 'w.' + w, '', { ph: k('words_ph') })}</label>`).join('')}
        <div class="settings-note settings-dim">${escHtml(k('words_note'))}</div></details></div>
    <div class="settings-section"><div class="settings-title">${escHtml(k('providers'))}</div>
      <table class="settings-table"><thead><tr><th>${escHtml(k('provider'))}</th><th>${escHtml(k('secret'))}</th><th>${escHtml(k('daily'))}</th><th>${escHtml(k('monthly'))}</th><th>${escHtml(k('cost'))}</th><th>${escHtml(k('over'))}</th><th></th></tr></thead><tbody>${provHtml}</tbody></table>
      <div class="settings-note settings-dim">${escHtml(k('providers_note'))}</div>
      <label>${escHtml(k('ceiling'))} ${field('num', 'ceiling', form.ceiling)}</label>
      <label>${escHtml(k('alert_at'))} ${field('num', 'alertAt', form.alertAt, { max: 1 })}</label></div>
    <div class="settings-section"><div class="settings-title">${escHtml(k('profiles'))}</div>
      <table class="settings-table"><thead><tr><th>${escHtml(k('profile'))}</th><th>${escHtml(k('ttl'))}</th><th>${escHtml(k('count'))}</th><th>${escHtml(k('order'))}</th></tr></thead><tbody>${profHtml}</tbody></table></div>
    <div class="settings-section"><div class="settings-title">${escHtml(k('limits'))}</div>
      <label>${escHtml(k('rate'))} ${field('num', 'rate', form.rate)}</label>
      <label>${escHtml(k('budget'))} ${field('num', 'budget', form.budget)}</label>
      <label>${escHtml(k('loop_max'))} ${field('num', 'loopMax', form.loopMax)}</label>
      <label>${escHtml(k('loop_window'))} ${field('num', 'loopWindow', form.loopWindow)}</label></div>
    <div class="settings-section"><button type="button" class="btn primary" data-act="save">${escHtml(k('save'))}</button>
      <input type="text" data-f="note" placeholder="${escHtml(k('note_ph'))}" maxlength="120" autocomplete="off">
      <button type="button" class="btn" data-act="purge">${escHtml(k('purge'))}</button>
      <button type="button" class="btn" data-act="reload">${escHtml(k('reload'))}</button>
      <span class="settings-note" data-msg></span></div>
    <div class="settings-section"><div class="settings-title">${escHtml(k('clients'))}</div>
      <table class="settings-table"><thead><tr><th>${escHtml(k('name'))}</th><th>${escHtml(k('rate_col'))}</th><th>${escHtml(k('budget_col'))}</th><th>${escHtml(k('used'))}</th><th></th></tr></thead><tbody>${tokHtml}</tbody></table>
      <div><input type="text" data-f="newname" placeholder="${escHtml(k('new_name'))}" maxlength="40" autocomplete="off"> ${field('num', 'newrate', '', { ph: k('rate_col') })} ${field('num', 'newbudget', '', { ph: k('budget_col') })}
        <button type="button" class="btn" data-act="addtoken">${escHtml(k('add_token'))}</button></div>
      <div class="settings-note" data-token></div></div>
    <div class="settings-section"><div class="settings-title">${escHtml(k('history'))}</div>
      <table class="settings-table"><tbody>${verHtml || `<tr><td>${escHtml(k('no_versions'))}</td></tr>`}</tbody></table></div>`;
  bind(body, state);
}

/** The form values as they are in the page right now. */
function readForm(body, state) {
  const v = name => body.querySelector(`[data-f="${name}"]`);
  const val = name => (v(name) ? v(name).value : '');
  const chk = name => !!(v(name) && v(name).checked);
  const f = formFromState(state);
  const out = { policy: val('policy'), minEngines: val('minEngines'), ceiling: val('ceiling'), alertAt: val('alertAt'),
    loopMax: val('loopMax'), loopWindow: val('loopWindow'), rate: val('rate'), budget: val('budget'),
    providers: {}, profiles: {}, types: {}, words: {} };
  for (const name of Object.keys(f.providers)) {
    out.providers[name] = { enabled: chk(`p.${name}.enabled`), keyEnv: val(`p.${name}.keyEnv`), daily: val(`p.${name}.daily`),
      monthly: val(`p.${name}.monthly`), cost: val(`p.${name}.cost`), allowOver: chk(`p.${name}.allowOver`) };
  }
  for (const n of PROFILES) out.profiles[n] = { ttl: val(`pr.${n}.ttl`), count: val(`pr.${n}.count`), order: val(`pr.${n}.order`) };
  for (const n of TYPES) out.types[n] = val(`t.${n}`);
  for (const w of ['news', 'code', 'local', 'lookup']) out.words[w] = val(`w.${w}`);
  return out;
}

function bind(body, state) {
  const say = (m, bad) => { const el = body.querySelector('[data-msg]'); if (el) { el.textContent = m; el.classList.toggle('settings-warn', !!bad); } };
  body.onclick = async ev => {
    const b = ev.target.closest('[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    try {
      if (act === 'save') {
        const r = buildOverlay(state, readForm(body, state));
        if (r.error) return say(k('bad_number', { field: r.error }), true);
        const note = body.querySelector('[data-f="note"]').value.trim();
        const out = await assist('/v1/app/search-admin/config', { space: false, method: 'PUT', body: { overlay: r.overlay, note } });
        toast(k('saved', { n: out.version }));
        return renderSearchAdmin(body);
      }
      if (act === 'rollback') { await assist('/v1/app/search-admin/config/rollback', { space: false, method: 'POST', body: { id: Number(b.dataset.id) } }); toast(k('rolled_back')); return renderSearchAdmin(body); }
      if (act === 'purge') { await assist('/v1/app/search-admin/cache/purge', { space: false, method: 'POST', body: {} }); return say(k('purged')); }
      if (act === 'reload') { await assist('/v1/app/search-admin/reload', { space: false, method: 'POST', body: {} }); toast(k('reloaded')); return renderSearchAdmin(body); }
      if (act === 'revoke') { await assist('/v1/app/search-admin/tokens/' + encodeURIComponent(b.dataset.name), { space: false, method: 'DELETE' }); return renderSearchAdmin(body); }
      if (act === 'addtoken') {
        const name = body.querySelector('[data-f="newname"]').value.trim();
        const rate = body.querySelector('[data-f="newrate"]').value;
        const bud = body.querySelector('[data-f="newbudget"]').value;
        const out = await assist('/v1/app/search-admin/tokens', { space: false, method: 'POST', body: { name, ...(rate ? { rate_per_min: Number(rate) } : {}), ...(bud ? { monthly_budget: Number(bud) } : {}) } });
        // the token exists only in this answer: show it once, do not keep it
        await renderSearchAdmin(body);
        const el = body.querySelector('[data-token]');
        if (el) el.textContent = k('token_once', { name: out.name, token: out.token });
      }
    } catch (e) {
      say(errorText(e), true);
    }
  };
}
