// SPDX-License-Identifier: MPL-2.0
/**
 * Video calls in the Messages tab: a strip with a button that opens a small panel (make a link, copy it, see the active calls,
 * let waiting guests in, end a call). API: /assist/v1/calls/video (brain-assist, the signed-in person). Pure helpers:
 * messaggi-video-model.js. Names and titles are only ever set with textContent.
 */
import { assist } from '../chat/client.js';
import { toast } from '../ui.js';
import { t } from '../i18n.js';
import * as M from './messaggi-video-model.js';

const links = new M.LinkMemory();
let dlg = null;
let timer = null;
let pageRefresh = null;     // set by showCall: the messages app's call page re-renders itself after an action

function el(tag, attrs = {}, text) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}
const tt = (k, v) => t(`tab.messaggi.video.${k}`, v);

/** Adds the strip once, just before the tab's own container. */
export function mount(host) {
  const parent = host?.parentNode;
  if (!parent || parent.querySelector(':scope > .vcall-strip')) return;
  const strip = el('div', { 'class': 'vcall-strip' });
  const b = el('button', { type: 'button', 'class': 'btn ghost' }, tt('open'));
  b.addEventListener('click', open);
  strip.appendChild(b);
  parent.insertBefore(strip, host);
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(tt('copied')); } catch { toast(text); }
}

function open() {
  if (!dlg) {
    dlg = el('dialog', { 'class': 'vcall-dialog', 'aria-labelledby': 'vcall-h' });
    document.body.appendChild(dlg);
    dlg.addEventListener('close', () => { clearInterval(timer); timer = null; });
  }
  render();
  if (!dlg.open) dlg.showModal();
  clearInterval(timer);
  timer = setInterval(refreshList, 8000);
}

function render() {
  dlg.textContent = '';
  const head = el('div', { 'class': 'vcall-head' });
  head.appendChild(el('h2', { id: 'vcall-h' }, tt('title')));
  const x = el('button', { type: 'button', 'class': 'btn ghost', 'aria-label': tt('close') }, tt('close'));
  x.addEventListener('click', () => dlg.close());
  head.appendChild(x);
  dlg.appendChild(head);
  dlg.appendChild(el('p', { 'class': 'hint' }, tt('intro')));
  dlg.appendChild(form());
  dlg.appendChild(el('div', { id: 'vcall-out', role: 'status' }));
  dlg.appendChild(el('h3', {}, tt('active')));
  dlg.appendChild(el('div', { id: 'vcall-list' }));
  refreshList();
}

function field(label, input) {
  const l = el('label', {}, label);
  l.appendChild(input);
  return l;
}
function check(name, label, on) {
  const i = el('input', { type: 'checkbox', name });
  i.checked = !!on;
  const l = el('label', { 'class': 'vcall-check' });
  l.appendChild(i);
  l.appendChild(document.createTextNode(' ' + label));
  return l;
}

function form() {
  const f = el('form', { 'class': 'vcall-form' });
  f.appendChild(field(tt('f_title'), el('input', { name: 'title', maxlength: '120', autocomplete: 'off' })));
  f.appendChild(field(tt('f_minutes'), el('input', { name: 'minutes', type: 'number', min: '1', max: '1440', value: String(M.DEFAULT_MINUTES) })));
  f.appendChild(field(tt('f_password'), el('input', { name: 'password', type: 'password', autocomplete: 'new-password', maxlength: '128' })));
  f.appendChild(check('lobby', tt('f_lobby'), false));
  f.appendChild(check('e2ee', tt('f_e2ee'), true));
  f.appendChild(check('recording', tt('f_recording'), false));
  f.appendChild(el('button', { type: 'submit', 'class': 'btn' }, tt('create')));
  f.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const d = new FormData(f);
    const body = M.createBody({ title: d.get('title'), minutes: d.get('minutes'), password: d.get('password'),
      lobby: d.has('lobby'), e2ee: d.has('e2ee'), recording: d.has('recording') });
    try {
      const r = await assist('/v1/calls/video', { method: 'POST', body, space: false });
      links.remember(r);
      f.reset();
      showCreated(r);
      refreshList();
    } catch (e) {
      toast(t(M.errorKey(e.code)));
    }
  });
  return f;
}

function showCreated(r) {
  const out = dlg.querySelector('#vcall-out');
  out.textContent = '';
  out.appendChild(el('p', { 'class': 'hint' }, tt('created')));
  out.appendChild(linkButtons(r.call_id));
}

function linkButtons(id) {
  const row = el('div', { 'class': 'vcall-row' });
  const g = links.guest(id), h = links.host(id);
  if (g) { const b = el('button', { type: 'button', 'class': 'btn' }, tt('copy_guest')); b.addEventListener('click', () => copy(g)); row.appendChild(b); }
  if (h) {
    const c = el('button', { type: 'button', 'class': 'btn ghost' }, tt('copy_host')); c.addEventListener('click', () => copy(h)); row.appendChild(c);
    const a = el('a', { 'class': 'btn ghost', href: h, target: '_blank', rel: 'noopener noreferrer' }, tt('open_host')); row.appendChild(a);
  }
  return row;
}

async function refreshList() {
  const box = dlg?.querySelector('#vcall-list');
  if (!box) { if (pageRefresh) pageRefresh(); return; }
  let calls;
  try { calls = (await assist('/v1/calls/video', { space: false })).calls; } catch (e) { box.textContent = t(M.errorKey(e.code)); return; }
  box.textContent = '';
  if (!calls.length) { box.appendChild(el('p', { 'class': 'hint' }, tt('none'))); return; }
  for (const c of calls) box.appendChild(await row(c));
}

async function row(c) {
  const li = el('div', { 'class': 'vcall-call' });
  const line = el('p', {});
  line.appendChild(el('strong', {}, c.title || c.call_id));
  line.appendChild(document.createTextNode(` · ${tt('until', { time: M.hhmm(c.expires_at) })} · ${tt('guests', { n: c.guests_joined })}`));
  if (c.lobby_pending) line.appendChild(document.createTextNode(` · ${tt('waiting_n', { n: c.lobby_pending })}`));
  if (c.recording_state === 'recording') line.appendChild(document.createTextNode(` · ${tt('recording_on')}`));
  li.appendChild(line);
  if (links.guest(c.call_id) || links.host(c.call_id)) li.appendChild(linkButtons(c.call_id));
  else li.appendChild(el('p', { 'class': 'hint' }, tt('key_lost')));
  const row2 = el('div', { 'class': 'vcall-row' });
  if (c.features.e2ee === false || links.key(c.call_id)) {
    const r = el('button', { type: 'button', 'class': 'btn ghost' }, tt('rotate'));
    r.addEventListener('click', async () => {
      try {
        const res = await assist(`/v1/calls/video/${c.call_id}/rotate`, { method: 'POST', body: { e2ee_key: links.key(c.call_id) || undefined }, space: false });
        links.setGuest(c.call_id, res.guest_url);
        toast(tt('rotated'));
        refreshList();
      } catch (e) { toast(t(M.errorKey(e.code))); }
    });
    row2.appendChild(r);
  }
  const act = M.recordAction(c);
  if (act) {
    const rb = el('button', { type: 'button', 'class': 'btn ghost', 'aria-pressed': String(act === 'stop') }, tt(act === 'stop' ? 'rec_stop' : 'rec_start'));
    rb.addEventListener('click', async () => {
      try {
        const body = { action: act };
        const key = links.key(c.call_id);
        if (act === 'start' && key) body.e2ee_key = key;
        await assist(`/v1/calls/video/${c.call_id}/recording`, { method: 'POST', body, space: false });
        refreshList();
      } catch (e) { toast(t(M.errorKey(e.code))); }
    });
    row2.appendChild(rb);
  }
  const end = el('button', { type: 'button', 'class': 'btn ghost' }, tt('end'));
  end.addEventListener('click', async () => {
    try { await assist(`/v1/calls/video/${c.call_id}`, { method: 'DELETE', space: false }); links.forget(c.call_id); toast(tt('ended')); refreshList(); } catch (e) { toast(t(M.errorKey(e.code))); }
  });
  row2.appendChild(end);
  li.appendChild(row2);
  if (c.lobby_pending) {
    try {
      const w = (await assist(`/v1/calls/video/${c.call_id}/lobby`, { space: false })).waiting;
      if (w.length) li.appendChild(el('p', { 'class': 'hint' }, tt('lobby')));
      for (const p of w) {
        const r3 = el('div', { 'class': 'vcall-row' });
        r3.appendChild(el('span', {}, p.name || '—'));
        for (const [admit, label] of [[true, tt('admit')], [false, tt('deny')]]) {
          const b = el('button', { type: 'button', 'class': 'btn ghost' }, label);
          b.addEventListener('click', async () => {
            try { await assist(`/v1/calls/video/${c.call_id}/lobby/${p.wait_id}`, { method: 'POST', body: { admit }, space: false }); refreshList(); } catch (e) { toast(t(M.errorKey(e.code))); }
          });
          r3.appendChild(b);
        }
        li.appendChild(r3);
      }
    } catch { /* the next refresh tries again */ }
  }
  return li;
}

/** The page of one call (the messages app's `#/call/<id>` route): its row, with the lobby and the end button. The links, and
 *  so the end-to-end key, are only known to the tab that made the call; the join itself happens on the call page. */
export async function showCall(host, id) {
  host.textContent = '';
  let c;
  try { c = await assist(`/v1/calls/video/${encodeURIComponent(id)}`, { space: false }); } catch (e) { host.appendChild(el('p', { 'class': 'hint', role: 'alert' }, t(M.errorKey(e.code)))); return; }
  pageRefresh = () => showCall(host, id);
  host.appendChild(await row(c));
  const again = el('button', { type: 'button', 'class': 'btn ghost' }, tt('refresh'));
  again.addEventListener('click', () => showCall(host, id));
  host.appendChild(again);
}
