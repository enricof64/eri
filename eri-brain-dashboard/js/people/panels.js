// SPDX-License-Identifier: MPL-2.0
/**
 * The people panels on a person's page (relations, timeline, commitments, photos, special dates) and the list tools (filters,
 * duplicates, merge). The controller around `views.js`: it loads each part on its own, so a part that is not switched on on the
 * server (flag off, work space) simply does not appear, and a part that fails says so without taking the others down.
 */
import * as M from './model.js';
import * as V from './views.js';
import { localToday } from './dates.js';

const SLOTS = ['dates', 'rel', 'cm', 'ix', 'ph'];

/**
 * @param host     the element that holds the panels (emptied)
 * @param opts     {source, id, detail, people: [{id,name}], h: {t,d,n,err}, isCurrent, open(id), today?}
 * @returns        {destroy}
 */
export function mountPanels(host, opts) {
  const { source: src, id, detail, h } = opts;
  const today = opts.today || (src.today || localToday());
  const alive = () => (opts.isCurrent ? opts.isCurrent() : true);
  const st = {
    tree: null, rows: [], suggestions: null, suggested: false, relForm: false, relError: '', relBusy: false,
    ix: null, ixKind: '', ixSource: '', ixForm: false, ixError: '', ixMore: false, ixLoading: false, ixEditing: null, ixSeq: 0,
    cm: null, cmForm: false, cmError: '',
    photos: null, phPicker: null, phError: '', phBusy: false,
  };
  host.innerHTML = SLOTS.map((s) => `<div data-slot="${s}"></div>`).join('');
  const slot = (s) => host.querySelector(`[data-slot="${s}"]`);
  const put = (s, html) => { const el = slot(s); if (el) el.innerHTML = html; };
  const selfName = () => (detail && detail.contact && detail.contact.complete_name) || '';
  const others = () => (opts.people || []).filter((p) => String(p.id) !== String(id));

  const drawDates = () => put('dates', V.datesHtml(h, { dates: M.upcomingDates(detail, today) }));
  const drawRel = () => { if (st.tree) put('rel', V.relationsHtml(h, { tree: M.treeView(st.tree), suggestions: st.suggestions, suggested: st.suggested, people: others(), form: st.relForm, error: st.relError, busy: st.relBusy, selfName: selfName() })); };
  const drawIx = () => { if (st.ix) put('ix', V.interactionsHtml(h, { view: M.timelineView(st.ix, { source: st.ixSource, kind: st.ixKind }), kind: st.ixKind, source: st.ixSource, form: st.ixForm, error: st.ixError, today, more: st.ixMore, loading: st.ixLoading, editing: st.ixEditing })); };
  const drawCm = () => { if (st.cm) put('cm', V.commitmentsHtml(h, { view: M.commitmentsView(st.cm, today), form: st.cmForm, error: st.cmError })); };
  const drawPh = () => { if (st.photos) put('ph', V.photosHtml(h, { ...st.photos, picker: st.phPicker, error: st.phError, busy: st.phBusy })); };

  /** Run one load; a part that is switched off disappears, another failure is shown in its slot. */
  async function part(name, fn, draw) {
    try { const r = await fn(); if (!alive()) return; draw(r); } catch (e) {
      if (!alive()) return;
      if (M.featureOff(e) || M.notHere(e)) { put(name, ''); return; }
      put(name, `<section class="cr-block cr-pim"><p class="cr-none" role="alert">${V.escHtml(h.t('tab.crm.pim_load_failed', { message: h.err(e) }))}</p></section>`);
    }
  }
  const loadTree = () => part('rel', async () => { const [tree, rows] = await Promise.all([src.tree(id), src.relations()]); return { tree, rows: rows.relations || [] }; },
    (r) => { st.tree = r.tree; st.rows = r.rows; drawRel(); });
  /** The timeline: the filter is the server's (so «load more» pages through the filtered list), a page is `M.IX_PAGE` rows, and
   *  «load more» asks for the rows up to the oldest day shown. A late answer of an older filter is dropped. */
  const ixFilter = (more) => ({ kind: st.ixKind, source: st.ixSource, ...(more ? { to: M.oldestDay(st.ix) } : {}) });
  const loadIx = (more = false) => {
    const seq = ++st.ixSeq;
    st.ixLoading = true;
    if (more || st.ix) drawIx();
    return part('ix', () => src.interactions(id, ixFilter(more)), (r) => {
      if (seq !== st.ixSeq) return;
      const rows = r.interactions || [];
      const before = more ? st.ix.length : -1;
      st.ix = more ? M.mergeById(st.ix, rows) : rows;
      st.ixMore = rows.length >= M.IX_PAGE && st.ix.length > before;       // a page that brought nothing new is the end
      st.ixLoading = false;
      drawIx();
    });
  };
  const loadCm = () => part('cm', () => src.commitments(id), (r) => { st.cm = r.commitments || []; drawCm(); });
  const loadPh = () => part('ph', async () => { const [r, l] = await Promise.all([src.photos(id), src.photoLinks(id).catch(() => ({ links: [] }))]); return { r, links: l.links || [] }; },
    ({ r, links }) => { st.photos = { linked: !!r.linked, links, assets: r.assets || [], more: !!r.more }; drawPh(); });

  drawDates();
  loadTree(); loadIx(); loadCm(); loadPh();

  /** A write: run it, reload the part, or show the refusal in its slot. */
  async function act(errKey, fn, reload) {
    try { await fn(); if (!alive()) return; st[errKey] = ''; await reload(); } catch (e) { st[errKey] = h.err(e); redraw(errKey); }
  }
  const redraw = (k) => ({ relError: drawRel, ixError: drawIx, cmError: drawCm, phError: drawPh }[k] || (() => {}))();
  const refresh = () => { if (opts.onChange) opts.onChange(); };

  const onClick = async (e) => {
    const b = e.target.closest('[data-pim]');
    if (!b || !host.contains(b)) return;
    const a = b.dataset.pim;
    const bid = b.dataset.id;
    if (a === 'open') { opts.open(bid); return; }
    // relations
    if (a === 'rel-add') { st.relForm = !st.relForm; drawRel(); return; }
    if (a === 'rel-cancel') { st.relForm = false; st.relError = ''; drawRel(); return; }
    if (a === 'rel-save') { e.preventDefault(); await saveRelation(); return; }
    if (a === 'rel-suggest') {
      st.relBusy = true; drawRel();
      try { const r = await src.suggestions(id); st.suggestions = r.suggestions || []; st.suggested = true; st.relError = ''; } catch (err) { st.relError = h.err(err); }
      st.relBusy = false; drawRel(); return;
    }
    if (a === 'rel-propose') { await act('relError', () => src.propose(), async () => { st.suggestions = null; st.suggested = false; await loadTree(); refresh(); }); return; }
    if (a === 'rel-confirm' || a === 'rel-remove') {
      const rid = M.findRelationId(st.rows, bid, b.dataset.type, id);
      if (rid == null) { st.relError = h.t('tab.crm.pim_rel_gone'); drawRel(); return; }
      await act('relError', () => (a === 'rel-confirm' ? src.confirmRelation(rid) : src.removeRelation(rid)), async () => { await loadTree(); refresh(); });
      return;
    }
    // timeline
    if (a === 'ix-kind') { st.ixKind = st.ixKind === b.dataset.kind ? '' : b.dataset.kind; st.ixEditing = null; await loadIx(); focusKind(st.ixKind); return; }
    if (a === 'ix-more') { await loadIx(true); return; }
    if (a === 'ixt-edit') { st.ixEditing = Number(bid); drawIx(); return; }
    if (a === 'ixt-cancel') { st.ixEditing = null; drawIx(); return; }
    if (a === 'ixt-save' || a === 'ixt-clear') {
      e.preventDefault();
      const text = a === 'ixt-clear' ? '' : String((formOf('ix-text') || {}).text || '').trim();
      await act('ixError', () => src.setInteractionText(bid, text), async () => { st.ixEditing = null; await loadIx(); });
      return;
    }
    if (a === 'ix-add') { st.ixForm = !st.ixForm; drawIx(); return; }
    if (a === 'ix-cancel') { st.ixForm = false; st.ixError = ''; drawIx(); return; }
    if (a === 'ix-save') {
      e.preventDefault();
      const f = formOf('ix');
      const body = M.interactionBody(f, today);
      if (!body) { st.ixError = h.t('tab.crm.pim_need_summary'); drawIx(); return; }
      await act('ixError', () => src.addInteraction(id, body), async () => { st.ixForm = false; await loadIx(); refresh(); });
      return;
    }
    // photos together: link to a person of the photo library, unlink, count the days
    if (a === 'ph-pick') { st.phPicker = { query: selfName(), busy: false, results: [], searched: false }; st.phError = ''; drawPh(); return; }
    if (a === 'ph-pick-cancel') { st.phPicker = null; st.phError = ''; drawPh(); return; }
    if (a === 'ph-search') {
      const q = ((formOf('ph') || {}).q || '').trim();
      st.phPicker = { ...(st.phPicker || {}), query: q, busy: true, results: [], searched: false }; drawPh();
      try { const r = await src.photoCandidates(q); st.phPicker = { query: q, busy: false, results: r.people || [], searched: true }; st.phError = ''; } catch (err) { st.phPicker = { ...st.phPicker, busy: false }; st.phError = h.err(err); }
      drawPh(); return;
    }
    if (a === 'ph-link') { await act('phError', () => src.photoLink(id, bid), async () => { st.phPicker = null; await loadPh(); refresh(); }); return; }
    if (a === 'ph-unlink') { await act('phError', () => src.photoUnlink(bid), async () => { await loadPh(); refresh(); }); return; }
    if (a === 'ph-sync') {
      st.phBusy = true; drawPh();
      try { await src.photoSync(id); st.phError = ''; } catch (err) { st.phError = h.err(err); }
      st.phBusy = false; await loadPh(); refresh(); return;
    }
    // commitments
    if (a === 'cm-add') { st.cmForm = !st.cmForm; drawCm(); return; }
    if (a === 'cm-cancel') { st.cmForm = false; st.cmError = ''; drawCm(); return; }
    if (a === 'cm-save') {
      e.preventDefault();
      const body = M.commitmentBody(formOf('cm'));
      if (!body) { st.cmError = h.t('tab.crm.pim_need_text'); drawCm(); return; }
      await act('cmError', () => src.addCommitment(id, body), async () => { st.cmForm = false; await loadCm(); refresh(); });
      return;
    }
    if (a === 'cm-open' || a === 'cm-done' || a === 'cm-dismiss') {
      const status = { 'cm-open': 'open', 'cm-done': 'done', 'cm-dismiss': 'dismissed' }[a];
      await act('cmError', () => src.setCommitment(bid, { status }), async () => { await loadCm(); refresh(); });
    }
  };
  const focusKind = (k) => { const el = host.querySelector(k ? `[data-kind="${k}"][data-pim="ix-kind"]` : '[data-pim="ix-kind"]'); if (el) el.focus(); };
  const formOf = (name) => {
    const f = host.querySelector(`[data-pim-form="${name}"]`);
    const o = {};
    if (f) for (const el of f.querySelectorAll('[name]')) o[el.name] = el.value;
    return o;
  };
  async function saveRelation() {
    const body = M.relationBody(id, formOf('rel'));
    if (!body) { st.relError = h.t('tab.crm.pim_rel_need'); drawRel(); return; }
    await act('relError', () => src.addRelation(body), async () => { st.relForm = false; await loadTree(); refresh(); });
  }
  const onChange = async (e) => {
    const s = e.target.closest('[data-pim-select="ix-source"]');
    if (s) { st.ixSource = s.value; st.ixEditing = null; await loadIx(); const el = host.querySelector('[data-pim-select="ix-source"]'); if (el) el.focus(); return; }
    // a side is offered only for the types that may carry one
    if (e.target.matches && e.target.matches('[data-pim-form="rel"] select[name="type"]')) {
      const lab = host.querySelector('[data-pim-form="rel"] [data-side]');
      if (lab) lab.hidden = !M.sidedOk(e.target.value);
    }
  };
  const onSubmit = (e) => { const f = e.target.closest('[data-pim-form]'); if (f) { e.preventDefault(); const sub = f.querySelector('[data-submit]'); if (sub) sub.click(); } };
  host.addEventListener('click', onClick);
  host.addEventListener('change', onChange);
  host.addEventListener('submit', onSubmit);
  return { destroy() { host.removeEventListener('click', onClick); host.removeEventListener('change', onChange); host.removeEventListener('submit', onSubmit); } };
}

/** Sets of person ids for the list filters: who has open commitments, who has something waiting to be confirmed. */
export async function loadFlags(src) {
  const flags = { open: new Set(), confirm: new Set() };
  const [open, prop, rels] = await Promise.allSettled([src.allCommitments('open'), src.allCommitments('proposed'), src.relations()]);
  if (open.status === 'fulfilled') for (const c of open.value.commitments || []) flags.open.add(Number(c.person_id));
  if (prop.status === 'fulfilled') for (const c of prop.value.commitments || []) flags.confirm.add(Number(c.person_id));
  if (rels.status === 'fulfilled') for (const r of rels.value.relations || []) if (r.source === 'proposed') { flags.confirm.add(Number(r.person_id)); flags.confirm.add(Number(r.other_id)); }
  return flags;
}

/** The merge dialog body is drawn by `views.mergeHtml`; this reads the choices and runs the merge of one group. */
export function mergeChoice(groups, root) {
  const out = [];
  groups.forEach((grp, i) => {
    const r = root.querySelector(`input[name="keep-${i}"]:checked`);
    if (r) out.push({ keep: grp.find((p) => String(p.id) === r.value), drop: grp.filter((p) => String(p.id) !== r.value) });
  });
  return out;
}

/**
 * The «to confirm» list at the top of the people tab: addresses the interactions ingest could not match with certainty. A person
 * picks the contact (or says it is none): only then is anything linked, and the next ingest writes the days. The part simply
 * stays empty when the ingest is off or there is nothing to confirm.
 * @returns {{destroy, reload}}
 */
export function mountToConfirm(host, { source: src, h, onChange }) {
  const st = { items: [], error: '' };
  const draw = () => { host.hidden = !st.items.length && !st.error; host.innerHTML = V.toConfirmHtml(h, st); };
  async function load() {
    try { const r = await src.toConfirm(); st.items = r.candidates || []; st.error = ''; } catch (e) { st.items = []; st.error = M.featureOff(e) || M.notHere(e) ? '' : h.err(e); }
    draw();
  }
  const onClick = async (e) => {
    const b = e.target.closest('[data-pim]');
    if (!b || !host.contains(b)) return;
    const a = b.dataset.pim;
    if (a !== 'cand-confirm' && a !== 'cand-dismiss') return;
    try {
      if (a === 'cand-confirm') await src.confirmCandidate(b.dataset.id, b.dataset.person); else await src.dismissCandidate(b.dataset.id);
      st.error = '';
      if (onChange) onChange();
    } catch (err) { st.error = h.err(err); }
    await load();
  };
  host.addEventListener('click', onClick);
  load();
  return { reload: load, destroy() { host.removeEventListener('click', onClick); } };
}
