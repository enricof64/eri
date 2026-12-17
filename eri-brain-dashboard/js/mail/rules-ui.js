// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail, the Rules screen (SPEC §941.5B): a table of rules (with a text description in each row, so nothing depends on colour),
 * an editor for one flat group of conditions, the preview («this rule would touch N messages»), enable only after a preview, apply,
 * order, import and export (a preview step first), and what a provider could run (Sieve, Gmail filter) with what it cannot say.
 * There is no «delete messages» action anywhere in it. Loading, empty and error states throughout.
 *
 * `mountRules(root, { client, t, doc, win, box })` -> `{ refresh, destroy }`.
 */
import { makeEl, stateBox } from './dom.js';
import * as R from './rules-model.js';

export function mountRules(root, { client, t, doc = document, win = window, box }) {
  const h = makeEl(doc);
  const { el } = h;
  const st = { loading: true, error: '', rules: [], editor: null, editId: '', preview: null, previewFor: '', compile: null, imp: null, busy: false, msg: '', applied: null };
  let destroyed = false;
  const code = e => String((e && e.code) || '').replace('mail.', '').replace('rule_too_many', 'rule_toomany');   // `_many` would read as a plural form
  const errText = e => {
    const c = code(e);
    return ['rules_need_copy', 'rule_preview_needed', 'rule_action_refused', 'rule_bad_condition', 'rule_toomany', 'rule_too_deep', 'rule_bad_action', 'rule_bad', 'rule_import', 'rule_order', 'rule_not_found', 'confirm_invalid'].includes(c)
      ? t(`tab.posta.rules.error.${c}`) : t('tab.posta.rules.error.generic');
  };

  async function load() {
    st.loading = true; draw();
    try { st.rules = (await client.rules(box.id)).rules || []; st.error = ''; } catch (e) { st.error = errText(e); }
    st.loading = false; draw();
  }
  async function act(fn) {
    st.busy = true; st.msg = ''; draw();
    try { await fn(); st.error = ''; } catch (e) { st.error = errText(e); }
    st.busy = false; draw();
  }
  const reload = async () => { st.rules = (await client.rules(box.id)).rules || []; };

  // ── description in words ─────────────────────────────────────────────────
  function words(r) {
    const d = R.describe(r);
    const cond = d.conditions.map(c => `${c.not ? t('tab.posta.rules.not') + ' ' : ''}${t(`tab.posta.rules.field.${c.field}`)} ${t(`tab.posta.rules.op.${c.op}`)} ${typeof c.value === 'boolean' ? t(c.value ? 'tab.posta.rules.yes' : 'tab.posta.rules.no') : c.value}`);
    const act = d.actions.map(a => t(`tab.posta.rules.action.${a.action}`) + (a.target ? ` «${a.target}»` : '') );
    return t('tab.posta.rules.words', { when: cond.join(d.join === 'any' ? ` ${t('tab.posta.rules.or')} ` : ` ${t('tab.posta.rules.and')} `), then: act.join(', ') }) + (d.stop ? ' ' + t('tab.posta.rules.stop_note') : '');
  }

  // ── table ─────────────────────────────────────────────────────────────────
  function table() {
    if (!st.rules.length) return el('div', { class: 'empty', text: t('tab.posta.rules.empty') });
    const tbl = el('table', { class: 'pm-table', 'aria-label': t('tab.posta.rules.title') },
      el('thead', {}, el('tr', {}, ['name', 'runs_in', 'what', 'state', 'ran', 'actions'].map(k => el('th', { scope: 'col', text: t(`tab.posta.rules.col.${k}`) })))));
    const body = el('tbody');
    st.rules.forEach((r, i) => {
      body.appendChild(el('tr', {},
        el('th', { scope: 'row', text: r.name }),
        el('td', {}, el('span', { class: 'pm-badge', text: t(`tab.posta.rules.target.${R.targetBadge(r)}`) })),
        el('td', { text: words(r) }),
        el('td', { text: r.enabled ? t('tab.posta.rules.on') : (r.previewed ? t('tab.posta.rules.off_previewed') : t('tab.posta.rules.off')) }),
        el('td', { text: t('tab.posta.rules.ran', { runs: r.runs || 0, n: r.touched || 0 }) }),
        el('td', { class: 'pm-rowactions' },
          btn('preview', () => doPreview(r)),
          r.enabled ? btn('disable', () => act(async () => { await client.ruleAction(box.id, r.id, 'disable'); await reload(); })) : btn('enable', () => act(async () => { await client.ruleAction(box.id, r.id, 'enable'); await reload(); }), !R.canEnable(r)),
          btn('apply', () => act(async () => { st.applied = { id: r.id, ...(await client.ruleAction(box.id, r.id, 'apply')) }; await reload(); }), !r.previewed),
          btn('edit', () => openEditor(r)), btn('compile', () => doCompile(r)),
          i > 0 ? btn('up', () => move(i, -1)) : null, i < st.rules.length - 1 ? btn('down', () => move(i, 1)) : null,
          btn('delete', () => { if (win.confirm(t('tab.posta.rules.delete_confirm', { name: r.name }))) act(async () => { await client.deleteRule(box.id, r.id); await reload(); }); }))));
    });
    tbl.appendChild(body);
    return tbl;
  }
  const btn = (key, fn, disabled = false) => el('button', { type: 'button', class: 'btn', disabled: disabled || st.busy ? '' : null, title: t(`tab.posta.rules.btn.${key}_hint`), onclick: fn, text: t(`tab.posta.rules.btn.${key}`) });
  const move = (i, d) => act(async () => { const ids = st.rules.map(r => r.id); [ids[i], ids[i + d]] = [ids[i + d], ids[i]]; st.rules = (await client.orderRules(box.id, ids)).rules; });

  async function doPreview(r) {
    await act(async () => { st.preview = R.previewFacts(await client.ruleAction(box.id, r.id, 'preview')); st.previewFor = r.name; await reload(); });
  }
  async function doCompile(r) {
    st.compile = null;
    await act(async () => {
      st.compile = { name: r.name, results: [] };
      for (const d of ['sieve', 'gmail']) {
        try { const c = await client.compileRule(box.id, r.id, d); st.compile.results.push({ dialect: d, text: c.text, warnings: c.warnings || [] }); }
        catch (e) { st.compile.results.push({ dialect: d, unsupported: (e.data && e.data.unsupported) || [], code: code(e) }); }
      }
    });
  }

  function previewPanel() {
    if (!st.preview) return null;
    const p = st.preview;
    const lines = [t('tab.posta.rules.preview.touch', { n: p.touch, checked: p.checked })];
    if (p.by.length) lines.push(p.by.map(x => t('tab.posta.rules.preview.by', { n: x.n, action: t(`tab.posta.rules.action.${x.action}`) })).join(', '));
    if (p.needsOrganise.length) lines.push(t('tab.posta.rules.preview.needs_organise', { actions: p.needsOrganise.map(a => t(`tab.posta.rules.action.${a}`)).join(', ') }));
    const sec = el('section', { class: 'pm-card', role: 'status', 'aria-label': t('tab.posta.rules.preview.title', { name: st.previewFor }) }, el('h3', { text: t('tab.posta.rules.preview.title', { name: st.previewFor }) }), lines.map(x => el('p', { text: x })));
    if (p.sample.length) sec.appendChild(el('ul', { class: 'pm-sample' }, p.sample.map(s => el('li', { text: `${s.from} · ${s.subject}` }))));
    return sec;
  }
  function appliedPanel() {
    if (!st.applied) return null;
    const a = st.applied; const n = Object.values(a.touched || {}).reduce((x, y) => x + y, 0);
    return el('p', { class: 'pm-note', role: 'status', text: t('tab.posta.rules.applied', { n, provider: a.provider_written || 0, pending: a.needs_organise || 0 }) });
  }
  function compilePanel() {
    if (!st.compile) return null;
    return el('section', { class: 'pm-card' }, el('h3', { text: t('tab.posta.rules.compile.title', { name: st.compile.name }) }), el('p', { class: 'pm-note', text: t('tab.posta.rules.compile.hint') }),
      st.compile.results.map(r => el('div', {}, el('h4', { text: t(`tab.posta.rules.compile.${r.dialect}`) }),
        r.text ? [el('pre', { class: 'pm-code', text: r.text }), ...r.warnings.map(w => el('p', { class: 'pm-note', text: t(`tab.posta.rules.compile.warn.${w}`) }))]
          : el('p', { class: 'pm-note', text: t('tab.posta.rules.compile.cannot', { what: (r.unsupported || []).map(u => t(R.FIELDS[u.field] ? 'tab.posta.rules.field.' + u.field : 'tab.posta.rules.action.' + u.field)).join(', ') || r.code }) }))));
  }

  // ── editor ────────────────────────────────────────────────────────────────
  function openEditor(r) {
    const f = r ? R.ruleToForm(r) : R.blankRule();
    if (!f) { st.error = t('tab.posta.rules.nested'); draw(); return; }
    st.editor = f; st.editId = r ? r.id : ''; draw();
  }
  function editor() {
    const f = st.editor;
    if (!f) return null;
    const name = el('input', { class: 'input', id: 'pm-rule-name', value: f.name, maxlength: '80', oninput: e => { f.name = e.target.value; } });
    const rows = el('div', { class: 'pm-conds' });
    f.conditions.forEach((c, i) => {
      const meta = R.FIELDS[c.field] || R.FIELDS.subject;
      const field = el('select', { class: 'input', 'aria-label': t('tab.posta.rules.col.field'), onchange: e => { c.field = e.target.value; const m = R.FIELDS[c.field]; c.op = m.ops[0]; c.value = m.type === 'bool' ? true : m.type === 'triage' ? 'newsletter' : ''; draw(); } },
        Object.keys(R.FIELDS).map(k => el('option', { value: k, selected: k === c.field ? '' : null, text: t(`tab.posta.rules.field.${k}`) })));
      const op = meta.ops.length > 1 ? el('select', { class: 'input', 'aria-label': t('tab.posta.rules.col.op'), onchange: e => { c.op = e.target.value; } },
        meta.ops.map(o => el('option', { value: o, selected: o === c.op ? '' : null, text: t(`tab.posta.rules.op.${o}`) }))) : el('span', { text: t(`tab.posta.rules.op.${meta.ops[0]}`) });
      let val;
      if (meta.type === 'triage') val = el('select', { class: 'input', 'aria-label': t('tab.posta.rules.col.value'), onchange: e => { c.value = e.target.value; } }, R.TRIAGE.map(x => el('option', { value: x, selected: x === c.value ? '' : null, text: t(`tab.posta.view.${x}`) })));
      else if (meta.type === 'bool') val = el('select', { class: 'input', 'aria-label': t('tab.posta.rules.col.value'), onchange: e => { c.value = e.target.value === 'true'; } }, [true, false].map(x => el('option', { value: String(x), selected: c.value === x ? '' : null, text: t(x ? 'tab.posta.rules.yes' : 'tab.posta.rules.no') })));
      else val = el('input', { class: 'input', type: meta.type === 'number' ? 'number' : 'text', 'aria-label': t('tab.posta.rules.col.value'), value: c.value ?? '', maxlength: '200', oninput: e => { c.value = e.target.value; } });
      rows.appendChild(el('div', { class: 'pm-cond' }, field, op, val,
        el('label', { class: 'pm-check' }, el('input', { type: 'checkbox', checked: c.not ? '' : null, onchange: e => { c.not = e.target.checked; } }), t('tab.posta.rules.not')),
        f.conditions.length > 1 ? el('button', { type: 'button', class: 'btn', onclick: () => { f.conditions.splice(i, 1); draw(); }, 'aria-label': t('tab.posta.rules.remove'), text: '×' }) : null));
    });
    const acts = el('div', { class: 'pm-conds' });
    f.then.forEach((a, i) => {
      const meta = R.ACTIONS.find(x => x.id === a.action) || R.ACTIONS[0];
      acts.appendChild(el('div', { class: 'pm-cond' },
        el('select', { class: 'input', 'aria-label': t('tab.posta.rules.col.action'), onchange: e => { a.action = e.target.value; a.target = ''; draw(); } },
          R.ACTIONS.map(x => el('option', { value: x.id, selected: x.id === a.action ? '' : null, text: t(`tab.posta.rules.action.${x.id}`) }))),
        meta.needs ? el('input', { class: 'input', type: meta.needs === 'days' ? 'number' : 'text', min: meta.needs === 'days' ? '1' : null, max: meta.needs === 'days' ? '90' : null, 'aria-label': t('tab.posta.rules.col.value'),
          placeholder: t(meta.needs === 'days' ? 'tab.posta.rules.days' : 'tab.posta.rules.name_it'), value: a.target, maxlength: '120', oninput: e => { a.target = e.target.value; } }) : null,
        meta.local ? el('span', { class: 'pm-note', text: t('tab.posta.rules.local_hint') }) : null,
        f.then.length > 1 ? el('button', { type: 'button', class: 'btn', onclick: () => { f.then.splice(i, 1); draw(); }, 'aria-label': t('tab.posta.rules.remove'), text: '×' }) : null));
    });
    return el('form', { class: 'pm-card pm-editor', onsubmit: e => { e.preventDefault(); save(); } },
      el('h3', { text: t(st.editId ? 'tab.posta.rules.edit' : 'tab.posta.rules.new') }),
      el('label', { class: 'pm-field', for: 'pm-rule-name' }, el('span', { text: t('tab.posta.rules.col.name') }), name),
      el('fieldset', {}, el('legend', { text: t('tab.posta.rules.when') }),
        el('select', { class: 'input', 'aria-label': t('tab.posta.rules.join'), onchange: e => { f.join = e.target.value; } }, ['all', 'any'].map(j => el('option', { value: j, selected: f.join === j ? '' : null, text: t(`tab.posta.rules.join_${j}`) }))), rows,
        el('button', { type: 'button', class: 'btn', onclick: () => { f.conditions.push({ field: 'subject', op: 'contains', value: '' }); draw(); }, text: t('tab.posta.rules.add_cond') })),
      el('fieldset', {}, el('legend', { text: t('tab.posta.rules.then') }), acts,
        f.then.length < 6 ? el('button', { type: 'button', class: 'btn', onclick: () => { f.then.push({ action: 'label', target: '' }); draw(); }, text: t('tab.posta.rules.add_action') }) : null,
        el('p', { class: 'pm-note', text: t('tab.posta.rules.no_delete') })),
      el('label', { class: 'pm-check' }, el('input', { type: 'checkbox', checked: f.stop ? '' : null, onchange: e => { f.stop = e.target.checked; } }), t('tab.posta.rules.stop')),
      el('p', { class: 'pm-note', text: t('tab.posta.rules.created_disabled') }),
      el('div', { class: 'pm-actions' }, el('button', { type: 'submit', class: 'btn btn-primary', disabled: st.busy ? '' : null, text: t('tab.posta.rules.save') }),
        el('button', { type: 'button', class: 'btn', onclick: () => { st.editor = null; draw(); }, text: t('tab.posta.cancel') })));
  }
  const save = () => act(async () => {
    const body = R.formToRule(st.editor);
    await client.saveRule(box.id, body, st.editId || '');
    st.editor = null; st.msg = t('tab.posta.rules.saved'); await reload();
  });

  // ── import / export ───────────────────────────────────────────────────────
  function ioPanel() {
    const ta = el('textarea', { class: 'input pm-json', rows: '5', 'aria-label': t('tab.posta.rules.import_label'), spellcheck: 'false', placeholder: '{"format": "eri.mail.rules/v1", …}' });
    const sec = el('section', { class: 'pm-card' }, el('h3', { text: t('tab.posta.rules.io') }),
      el('div', { class: 'pm-actions' }, btn('export', () => act(async () => { const d = await client.exportRules(box.id); ta.value = JSON.stringify(d, null, 1); })),
        btn('import_preview', () => act(async () => {
          const r = R.parseRulesFile(ta.value);
          if (!r.ok) { st.error = t('tab.posta.rules.error.rule_import'); return; }
          st.imp = await client.importRules(box.id, { document: r.document });
        }))), ta);
    if (st.imp) {
      sec.appendChild(el('p', { role: 'status', text: t('tab.posta.rules.import_plan', { create: st.imp.would_create.length, replace: st.imp.would_replace.length, bad: st.imp.conflicts.length }) }));
      sec.appendChild(el('div', { class: 'pm-actions' }, btn('import_commit', () => act(async () => { await client.importRules(box.id, { confirm_token: st.imp.confirm_token }); st.imp = null; st.msg = t('tab.posta.rules.imported'); await reload(); })),
        btn('import_cancel', () => { st.imp = null; draw(); })));
    }
    return sec;
  }

  function draw() {
    if (destroyed) return;
    h.clear(root);
    root.appendChild(el('h2', { class: 'pm-screen-title', text: t('tab.posta.rules.heading', { name: box.label || box.address || box.id }) }));
    root.appendChild(el('p', { class: 'pm-note', text: t(box.write && box.write.enabled && box.write.operator ? 'tab.posta.rules.depth_organise' : 'tab.posta.rules.depth_connect') }));
    if (st.loading) { root.appendChild(stateBox(h, t, 'loading')); return; }
    if (st.error) root.appendChild(stateBox(h, t, 'error', st.error));
    if (st.msg) root.appendChild(el('p', { class: 'pm-note', role: 'status', text: st.msg }));
    root.appendChild(el('div', { class: 'pm-actions' }, el('button', { type: 'button', class: 'btn btn-primary', disabled: st.busy || st.editor ? '' : null, onclick: () => openEditor(null), text: t('tab.posta.rules.new') })));
    for (const x of [editor(), table(), previewPanel(), appliedPanel(), compilePanel(), ioPanel()]) if (x) root.appendChild(x);
  }

  load();
  return { refresh: load, destroy() { destroyed = true; }, get state() { return st; } };
}
