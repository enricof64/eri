# SPDX-License-Identifier: AGPL-3.0-only
"""The compact reading of a page (SPEC §157.2).

One script, run in every frame of the page, numbers the elements a person
could interact with (links, buttons, fields, selects, checkboxes, ARIA
widgets) by setting a per-session RANDOM data attribute on them
(`data-eri-<16 hex>`: a page cannot pre-set or spoof it), and returns for each
one what the policy and the model need: role, accessible name, type, form,
the dialog it sits in, a few attributes that say «payment» or «password».
It also returns the page's visible text (a window of it), headings, forms
and scroll position.

brain-assist turns this into a few lines of text for the model; the API
keeps the element facts so that `act(expect=…)` can check that what is
clicked is what was judged (`fingerprint`).
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict

# Helpers shared by every script, so that the element facts (and so the
# fingerprint) are computed the same way when judged, executed and resolved.
COMMON_JS = r"""
  const doc = document;
  const clip = (s, n) => { s = String(s || '').replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
  const visible = el => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && Number(s.opacity) > 0.05;
  };
  const byIds = ids => String(ids || '').split(/\s+/).map(i => doc.getElementById(i)).filter(Boolean)
    .map(e => e.innerText || e.textContent || '').join(' ');
  // every element of the document, open shadow roots included (document order,
  // a shadow tree right after its host); bounded so a huge page stays cheap
  const deepAll = cap => {
    const out = [];
    const walk = (root, depth) => {
      for (const e of root.querySelectorAll('*')) {
        if (out.length >= cap) return;
        out.push(e);
        if (e.shadowRoot && depth < 12) walk(e.shadowRoot, depth + 1);
      }
    };
    walk(doc, 0);
    return out;
  };
  const roots = () => {
    const rs = [doc];
    for (let i = 0; i < rs.length && rs.length < 400; i++)
      for (const e of rs[i].querySelectorAll('*')) if (e.shadowRoot) rs.push(e.shadowRoot);
    return rs;
  };
  const deepFind = (attr, ref) => {
    const sel = '[' + attr + '="' + ref + '"]';
    const a = doc.querySelector(sel);
    if (a) return a;
    for (const r of roots()) { const e = r.querySelector(sel); if (e) return e; }
    return null;
  };
  const parentOf = n => n.parentNode && n.parentNode.host ? n.parentNode.host : n.parentNode;
  const inside = (el, hit) => { for (let n = hit; n; n = parentOf(n)) if (n === el) return true; return false; };
  // a click on the <label> of a control is a click on the control (a visually-hidden checkbox
  // inside its label, a radio under an overlaid label): that hit REACHES it
  const reaches = (el, hit) => {
    if (inside(el, hit)) return true;
    for (let n = hit; n; n = parentOf(n)) if (n.tagName === 'LABEL') return !!(n.control && n.control === el);
    return false;
  };
  // the topmost element at a CLIENT point, through open shadow roots
  const deepAt = (x, y) => {
    let e = doc.elementFromPoint(x, y);
    while (e && e.shadowRoot) { const i = e.shadowRoot.elementFromPoint(x, y); if (!i || i === e) break; e = i; }
    return e;
  };
  const implicitRole = el => {
    const t = el.tagName.toLowerCase();
    if (el.getAttribute('role')) return el.getAttribute('role').toLowerCase();
    if (t === 'a') return 'link';
    if (t === 'button' || t === 'summary') return 'button';
    if (t === 'select') return 'combobox';
    if (t === 'textarea') return 'textbox';
    if (t === 'input') {
      const ty = (el.getAttribute('type') || 'text').toLowerCase();
      if (['submit', 'button', 'reset', 'image'].includes(ty)) return 'button';
      if (ty === 'checkbox') return 'checkbox';
      if (ty === 'radio') return 'radio';
      if (ty === 'search') return 'searchbox';
      if (ty === 'range') return 'slider';
      if (ty === 'file') return 'file';
      return 'textbox';
    }
    if (el.isContentEditable) return 'textbox';
    return 'clickable';
  };
  // getAttribute, never form.action/.elements/.id: an input named «action»
  // or «elements» shadows those properties (DOM clobbering)
  const formAction = f => { try { return new URL(f.getAttribute('action') || '', location.href).href.slice(0, 200); } catch (e) { return ''; } };
  const ICON_RX = /(?:^|[\s_-])(?:icon|icons|fa|fas|far|fab|bi|mdi|ti|ri|lucide|material-icons|glyphicon|codicon|feather)(?:$|[\s_-])/i;
  // an icon-only control often carries its meaning in a class like «fa-trash-can»
  const iconHint = el => {
    const cands = [el].concat(Array.from(el.querySelectorAll ? el.querySelectorAll('i,span,svg,use,[class]') : []).slice(0, 6));
    for (const c of cands) {
      const cls = typeof c.className === 'string' ? c.className : (c.getAttribute && c.getAttribute('class')) || '';
      if (!cls || !ICON_RX.test(cls)) continue;
      const toks = cls.split(/\s+/).filter(x => /[a-z]-[a-z]/i.test(x) && !/^(icon|fa|bi|mdi|ti|ri)-?(sm|lg|xs|2x|3x|fw|spin|solid|regular|outline)$/i.test(x));
      const t = toks.length ? toks[toks.length - 1].replace(/^(?:icon|fa|fas|far|fab|bi|mdi|ti|ri|lucide|glyphicon|codicon|feather)[-_]/i, '').replace(/[-_]+/g, ' ') : '';
      if (t) return t + ' icon';
    }
    return '';
  };
  // text next to a control that has no name of its own (a div checkbox, an icon in a row)
  const nearbyText = el => {
    const own = s => clip(s, 40);
    const p = el.parentElement;
    if (p) {
      const t = own(p.innerText || '');
      const kids = p.querySelectorAll('a,button,input,select,textarea,[role=button],[tabindex]').length;
      if (t && t.length <= 40 && kids <= 1) return t;
    }
    for (const sib of [el.previousElementSibling, el.nextElementSibling]) {
      if (sib && !sib.matches('a,button,input,select,textarea,[role=button],script,style,template,noscript,canvas')) {
        const t = own(sib.innerText || '');
        if (t) return t;
      }
    }
    return '';
  };
  const nameOf = el => {
    let n = el.getAttribute('aria-label') || byIds(el.getAttribute('aria-labelledby'));
    const t = el.tagName.toLowerCase();
    if (!n && el.labels && el.labels.length) n = Array.from(el.labels).map(l => l.innerText).join(' ');
    if (!n && t === 'input') {
      const ty = (el.getAttribute('type') || '').toLowerCase();
      if (['submit', 'button', 'reset'].includes(ty)) n = el.value;
      if (ty === 'image') n = el.getAttribute('alt');
    }
    if (!n && !['input', 'select', 'textarea'].includes(t)) n = el.innerText || el.textContent;
    if (!n) { const img = el.querySelector && el.querySelector('img[alt]'); if (img) n = img.getAttribute('alt'); }
    if (!n && el.querySelector) {
      const st = el.querySelector('svg > title');
      if (st) n = st.textContent;
      if (!n) { const d = el.querySelector('[aria-label],[title]'); if (d) n = d.getAttribute('aria-label') || d.getAttribute('title'); }
    }
    if (!n) n = el.getAttribute('data-tooltip') || el.getAttribute('data-title') || el.getAttribute('data-original-title') || el.getAttribute('data-label') || '';
    if (!n) n = el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '';
    if (!n && !['input', 'select', 'textarea'].includes(t)) n = iconHint(el);
    if (!n) n = nearbyText(el);
    return clip(n, 120);
  };
  const PAY_RX = /(^|[-_ ])(cc|card|carta|cvv|cvc|csc|iban|bic|swift|expiry|scadenza|cardnumber|ccnumber)([-_ ]|$)/i;
  const isPayField = el => {
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (ac.startsWith('cc-')) return true;
    return PAY_RX.test(el.getAttribute('name') || '') || PAY_RX.test(el.id || '');
  };
  const SEL = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],' +
    '[role=checkbox],[role=radio],[role=switch],[role=tab],[role=menuitem],[role=option],' +
    '[role=combobox],[role=textbox],[role=searchbox],[contenteditable=""],[contenteditable=true],' +
    '[onclick],[tabindex]:not([tabindex="-1"])';
  const isPointer = el => getComputedStyle(el).cursor === 'pointer';
  const nativeHit = el => (el.matches && el.matches(SEL)) || typeof el.onclick === 'function';
  const formInfoOf = (f, i) => {
    const fields = Array.from(f.querySelectorAll('input,select,textarea,button')).filter(e => (e.getAttribute('type') || '').toLowerCase() !== 'hidden' && visible(e));
    const submits = fields.filter(e => (e.tagName === 'BUTTON' && (e.getAttribute('type') || 'submit').toLowerCase() === 'submit')
      || (e.tagName === 'INPUT' && ['submit', 'image'].includes((e.type || '').toLowerCase())));
    let heading = f.getAttribute('aria-label') || byIds(f.getAttribute('aria-labelledby'));
    if (!heading) { const lg = f.querySelector('legend,h1,h2,h3,h4'); if (lg) heading = lg.innerText; }
    return {
      index: i, action: formAction(f), method: (f.getAttribute('method') || 'get').toLowerCase(),
      fields: fields.filter(e => !['BUTTON'].includes(e.tagName) && !['submit', 'button', 'image', 'reset'].includes((e.type || '').toLowerCase())).length,
      text_fields: fields.filter(e => e.tagName === 'TEXTAREA' || (e.tagName === 'INPUT' && ['text', 'email', 'tel', 'number', 'url', 'search', ''].includes((e.type || '').toLowerCase()))).length,
      has_password: fields.some(e => (e.type || '').toLowerCase() === 'password'),
      has_payment: fields.some(isPayField),
      has_file: fields.some(e => (e.type || '').toLowerCase() === 'file'),
      search: f.getAttribute('role') === 'search' || !!f.closest('[role=search]') || fields.some(e => (e.type || '').toLowerCase() === 'search')
        || /search|cerca|ricerca|suche|recherche|buscar|query/i.test((f.getAttribute('action') || '') + ' ' + (f.getAttribute('id') || '') + ' ' + (f.getAttribute('class') || '')),
      submits: submits.map(nameOf).slice(0, 4),
      heading: clip(heading, 100),
    };
  };
  // the facts the policy and the model need about ONE element (a snapshot
  // line, or the element a visual point resolved to)
  const itemOf = (el, n, forms) => {
    const t = el.tagName.toLowerCase();
    const role = implicitRole(el);
    const ty = t === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : (t === 'button' ? (el.getAttribute('type') || 'submit').toLowerCase() : '');
    const r = el.getBoundingClientRect();
    const dlg = el.closest('dialog,[role=dialog],[role=alertdialog],[aria-modal=true]');
    const banner = el.closest('[id*=cookie i],[class*=cookie i],[id*=consent i],[class*=consent i],[id*=gdpr i],[class*=gdpr i]');
    const item = {ref: n, tag: t, role, type: ty, name: nameOf(el),
      in_view: r.bottom > 0 && r.top < innerHeight,
      disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
      required: !!el.required, form: el.form ? forms.indexOf(el.form) : -1,
      form_action: el.form ? formAction(el.form) : ''};
    if (t === 'a' && el.href) item.href = clip(el.href, 200);
    if (['input', 'textarea'].includes(t) && ty !== 'password') item.value = clip(el.value, 60);
    if (t === 'select') {
      item.options = Array.from(el.options).slice(0, 12).map(o => clip(o.label || o.text, 40));
      item.value = el.selectedIndex >= 0 ? clip(el.options[el.selectedIndex].label, 40) : '';
    }
    if (['checkbox', 'radio'].includes(ty) || ['checkbox', 'radio', 'switch'].includes(role))
      item.checked = el.checked === true || el.getAttribute('aria-checked') === 'true';
    if (ty === 'password') item.password = true;
    if (ty === 'file') item.file = true;
    if (isPayField(el)) item.payment = true;
    const ac = el.getAttribute('autocomplete'); if (ac) item.autocomplete = clip(ac, 30);
    const nm = el.getAttribute('name'); if (nm) item.field = clip(nm, 40);
    if (dlg) item.dialog = clip(dlg.getAttribute('aria-label') || dlg.innerText, 160);
    if (banner) item.banner = true;
    return item;
  };
"""

SNAPSHOT_JS = r"""
(args) => {
  const {attr, start, maxEls, textChars, textOffset, find} = args;
""" + COMMON_JS + r"""
  // (the elements of a visual step waiting for approval carry ANOTHER attribute: untouched here)
  for (const r of roots()) for (const el of r.querySelectorAll('[' + attr + ']')) el.removeAttribute(attr);
  const forms = Array.from(doc.forms);
  const formInfo = forms.map(formInfoOf);
  const VW = innerWidth, VH = innerHeight;
  const SKIP = new Set(['SCRIPT', 'STYLE', 'HEAD', 'META', 'LINK', 'TITLE', 'NOSCRIPT', 'HTML', 'BODY', 'TEMPLATE', 'BR']);
  const all = deepAll(8000);
  const cand = [];
  for (const el of all) {
    if (SKIP.has(el.tagName) || (el instanceof SVGElement && el.tagName.toLowerCase() !== 'svg' && !el.matches(SEL))) continue;
    if (cand.length >= 800) break;
    if (el.tagName === 'INPUT' && (el.type || '').toLowerCase() === 'hidden') continue;
    let native = nativeHit(el), ptr = false;
    if (!native) {
      // a handler added with addEventListener is invisible to the DOM: the
      // cheap tell is the pointer cursor on the OUTERMOST element of a chain
      if (!isPointer(el)) continue;
      const p = parentOf(el);
      if (p && p.nodeType === 1 && !SKIP.has(p.tagName) && isPointer(p)) continue;
      ptr = true;
    }
    if (!visible(el)) continue;
    if (el.closest('[aria-hidden=true]')) continue;
    const r = el.getBoundingClientRect();
    if (ptr && r.width * r.height > 0.5 * VW * VH) continue;      // a wrapper, not a control
    // a link wrapping a button (or the reverse): keep the outer one only
    const outer = el.parentElement && el.parentElement.closest(SEL);
    if (outer && outer !== el && visible(outer) && ['A', 'BUTTON'].includes(outer.tagName)) continue;
    cand.push({el, r, ptr});
  }
  // a pointer wrapper and its child with almost the same box are one control: keep the inner
  const iou = (a, b) => { const ix = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)),
    iy = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)); const i = ix * iy;
    return i / (a.width * a.height + b.width * b.height - i); };
  const kept = cand.filter(m => !(m.ptr && cand.some(o => o !== m && o.el !== m.el && inside(m.el, o.el) && iou(m.r, o.r) > 0.9)));
  // how much of the element a click could really reach (5x5 hit test)
  const reach = m => {
    const r = m.r;
    const x0 = Math.max(0, r.left), y0 = Math.max(0, r.top), x1 = Math.min(VW - 1, r.right), y1 = Math.min(VH - 1, r.bottom);
    if (x1 - x0 < 1 || y1 - y0 < 1) return null;
    const K = Math.max(2, Math.min(5, Math.ceil(Math.min(x1 - x0, y1 - y0) / 3)));
    let ok = 0;
    for (let i = 0; i < K; i++) for (let j = 0; j < K; j++) {
      const h = deepAt(x0 + (x1 - x0) * (i + 0.5) / K, y0 + (y1 - y0) * (j + 0.5) / K);
      if (h && reaches(m.el, h)) ok++;
    }
    return ok / (K * K);
  };
  for (const m of kept) { m.frac = reach(m); m.rank = m.frac === null ? 1 : (m.frac > 0 ? 0 : 2); }
  const findRx = find ? String(find).toLowerCase() : '';
  const ordered = kept.map((m, i) => ({m, i})).sort((a, b) => a.m.rank - b.m.rank || a.i - b.i).map(x => x.m);
  const els = [];
  let total = 0, n = start;
  for (const m of ordered) {
    const el = m.el;
    total++;
    const role = implicitRole(el);
    const name = nameOf(el);
    if (findRx && !(name.toLowerCase().includes(findRx) || role.includes(findRx))) continue;
    if (els.length >= maxEls) continue;
    el.setAttribute(attr, String(n));
    const item = itemOf(el, n, forms);
    if (m.frac !== null && m.frac !== undefined) item.reach = +m.frac.toFixed(2);
    if (m.frac === 0) item.covered = true;
    if (m.ptr) item.pointer = true;
    els.push(item);
    n++;
  }
  let text = '';
  let textTotal = 0;
  if (textChars > 0 && doc.body) {
    const main = doc.querySelector('main,[role=main],article') || doc.body;
    const raw = (main.innerText || '').split('\n').map(s => s.replace(/\s+/g, ' ').trim()).filter(Boolean).join('\n');
    textTotal = raw.length;
    text = raw.slice(textOffset, textOffset + textChars);
  }
  const heads = Array.from(doc.querySelectorAll('h1,h2')).filter(visible).slice(0, 8).map(h => clip(h.innerText, 100));
  const canvases = Array.from(doc.querySelectorAll('canvas')).filter(c => { const r = c.getBoundingClientRect(); return r.width * r.height > 0.25 * VW * VH; }).length;
  return {url: location.href, title: clip(doc.title, 150), elements: els, next: n, total, forms: formInfo,
    headings: heads, text, text_total: textTotal, text_offset: textOffset, canvases,
    has_password: !!doc.querySelector('input[type=password]'),
    has_payment: Array.from(doc.querySelectorAll('input,select')).some(isPayField),
    scroll: {y: Math.round(scrollY), h: Math.round(doc.documentElement.scrollHeight), vh: innerHeight}};
}
"""

# Re-reads ONE numbered element (for `inspect` and the check before an act):
# the same facts as above, or null when it is gone.
ELEMENT_JS = r"""
([attr, ref]) => {
""" + COMMON_JS + r"""
  const el = deepFind(attr, ref);
  if (!el) return null;
  const t = el.tagName.toLowerCase();
  const ty = t === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : (t === 'button' ? (el.getAttribute('type') || 'submit').toLowerCase() : '');
  return {tag: t, type: ty, name: nameOf(el), href: t === 'a' && el.href ? clip(el.href, 200) : '',
    form_action: el.form ? formAction(el.form) : '', visible: visible(el),
    disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true'};
}
"""

HIGHLIGHT_JS = r"""
([attr, ref, on]) => {
  const find = () => {
    const sel = '[' + attr + '="' + ref + '"]';
    let e = document.querySelector(sel);
    if (e) return e;
    const rs = [document];
    for (let i = 0; i < rs.length && rs.length < 400; i++) {
      for (const h of rs[i].querySelectorAll('*')) if (h.shadowRoot) rs.push(h.shadowRoot);
      e = rs[i].querySelector(sel);
      if (e) return e;
    }
    return null;
  };
  const el = find();
  if (!el) return false;
  if (on) {
    el.scrollIntoView({block: 'center', inline: 'nearest'});
    el.dataset.eriOutline = el.style.outline || '';
    el.style.outline = '4px solid #e8590c';
    el.style.outlineOffset = '2px';
  } else {
    el.style.outline = el.dataset.eriOutline || '';
    delete el.dataset.eriOutline;
  }
  return true;
}
"""

# A crosshair at a CLIENT point, for the approval card of a visual step that
# resolved to nothing («this is where the model pointed»). Removed after the shot.
CROSS_JS = r"""
([x, y, on]) => {
  const id = 'eri-cross-' + 'x';
  const old = document.getElementById(id);
  if (old) old.remove();
  if (!on) return true;
  const d = document.createElement('div');
  d.id = id;
  d.style.cssText = 'position:fixed;z-index:2147483647;pointer-events:none;left:' + (x - 14) + 'px;top:' + (y - 14) +
    'px;width:28px;height:28px;border:3px solid #e8590c;border-radius:50%;box-shadow:0 0 0 2px #fff;background:rgba(232,89,12,.15)';
  document.documentElement.appendChild(d);
  return true;
}
"""

# Where can a click really land on this element? Scrolls it into view when it
# is entirely outside, hit-tests a grid of points through shadow roots, and
# returns the visible sample nearest the visible centroid (the centre when it
# is reachable), relative to the element's padding box (Playwright's
# `position`). `want` = a point the caller prefers, kept when it still hits.
CLICKPOINT_JS = r"""
([attr, ref, want]) => {
""" + COMMON_JS + r"""
  const el = deepFind(attr, ref);
  if (!el) return null;
  const VW = innerWidth, VH = innerHeight;
  let r = el.getBoundingClientRect();
  if (r.bottom <= 0 || r.top >= VH || r.right <= 0 || r.left >= VW) {
    el.scrollIntoView({block: 'center', inline: 'center'});
    r = el.getBoundingClientRect();
  }
  const ox = r.left + el.clientLeft, oy = r.top + el.clientTop;
  const x0 = Math.max(0, r.left), y0 = Math.max(0, r.top), x1 = Math.min(VW - 1, r.right), y1 = Math.min(VH - 1, r.bottom);
  const out = (x, y, frac, via) => ({pos: [x - ox, y - oy], pt: [x, y], frac, via: via || '', rect: [r.left, r.top, r.width, r.height]});
  if (x1 - x0 < 1 || y1 - y0 < 1) return {pos: [0, 0], pt: [0, 0], frac: 0, off: true, obstructor: ''};
  // 0 = not the element, 1 = the element itself, 2 = its <label> (a click there activates it)
  const kind = (x, y) => { const h = deepAt(x, y); return !h ? 0 : (inside(el, h) ? 1 : (reaches(el, h) ? 2 : 0)); };
  if (want && want.length === 2) {
    const x = ox + want[0], y = oy + want[1], k = (x >= 0 && y >= 0 && x < VW && y < VH) ? kind(x, y) : 0;
    if (k) return out(x, y, 1, k === 2 ? 'label' : '');
  }
  const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  const kc = kind(cx, cy);
  if (kc) return out(cx, cy, 1, kc === 2 ? 'label' : '');
  const K = Math.max(2, Math.min(7, Math.ceil(Math.min(x1 - x0, y1 - y0) / 3)));
  const ok = [];
  for (let i = 0; i < K; i++) for (let j = 0; j < K; j++) {
    const x = x0 + (x1 - x0) * (i + 0.5) / K, y = y0 + (y1 - y0) * (j + 0.5) / K;
    const k = kind(x, y);
    if (k) { const pt = [x, y]; pt.k = k; ok.push(pt); }
  }
  if (!ok.length) {
    const h = deepAt(cx, cy);
    let desc = '';
    if (h) {
      const s = getComputedStyle(h);
      let fixed = false;
      for (let n = h; n && n.nodeType === 1; n = parentOf(n)) { const p = getComputedStyle(n).position; if (p === 'fixed' || p === 'sticky') { fixed = true; break; } }
      desc = h.tagName.toLowerCase() + (fixed ? ' (fixed or sticky)' : '') + (Number(s.opacity) < 0.05 ? ' (transparent)' : '');
    }
    return {pos: [0, 0], pt: [cx, cy], frac: 0, obstructor: desc};
  }
  const mx = ok.reduce((a, p) => a + p[0], 0) / ok.length, my = ok.reduce((a, p) => a + p[1], 0) / ok.length;
  ok.sort((a, b) => (a[0] - mx) ** 2 + (a[1] - my) ** 2 - ((b[0] - mx) ** 2 + (b[1] - my) ** 2));
  return out(ok[0][0], ok[0][1], ok.length / (K * K), ok[0].k === 2 ? 'label' : '');
}
"""

# A cheap fingerprint of «what the page shows», before and after a click:
# did anything change? (text, address, dialogs, ticked boxes, ARIA states)
STATE_JS = r"""
() => {
  const parts = [location.href, String((document.body && document.body.innerText) || '').slice(0, 20000)];
  parts.push(String(document.querySelectorAll('dialog[open],[role=dialog],[aria-modal=true]').length));
  parts.push(Array.from(document.querySelectorAll('input:checked')).length + ':' + Array.from(document.querySelectorAll('input')).map(i => i.value).slice(0, 60).join('|'));
  parts.push(Array.from(document.querySelectorAll('[aria-expanded],[aria-pressed],[aria-selected],[aria-checked],[aria-current]'))
    .map(e => ['aria-expanded', 'aria-pressed', 'aria-selected', 'aria-checked', 'aria-current'].map(a => e.getAttribute(a)).join(',')).join(';'));
  parts.push(String(document.querySelectorAll('*').length));
  let h = 5381;
  const s = parts.join('\u0001');
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0;
  return h;
}
"""

# What is under a CLIENT point of THIS frame's viewport (handle passed in), as
# the facts a snapshot line has: the nearest interactive ancestor of the hit
# element (shadow roots crossed), or the hit itself when it is opaque (canvas,
# video…: «a click here lands on it, but nothing inside it can be inspected»).
RESOLVE_JS = r"""
(hit, args) => {
  const {attr, ref, x, y} = args;
""" + COMMON_JS + r"""
  const OPAQUE = new Set(['canvas', 'video', 'embed', 'object', 'audio']);
  const tag = hit.tagName.toLowerCase();
  const flags = {has_password: !!doc.querySelector('input[type=password]'),
    has_payment: Array.from(doc.querySelectorAll('input,select')).some(isPayField)};
  let target = null, opaque = false;
  if (OPAQUE.has(tag)) { target = hit; opaque = true; }
  else {
    // a click on a label is a click on its control, unless something clickable of its own
    // (a link in «I agree to the <a>terms</a>») sits between the hit and the label
    let lab = null;
    for (let n = hit; n && n.nodeType === 1; n = parentOf(n)) { if (n.tagName === 'LABEL') { lab = n; break; } if (nativeHit(n)) break; }
    if (lab && lab.control) target = lab.control;
  }
  if (!target && !opaque) {
    for (let n = hit; n && n.nodeType === 1 && n !== doc.body && n !== doc.documentElement; n = parentOf(n)) {
      if (nativeHit(n)) { target = n; break; }
    }
    if (!target && isPointer(hit)) {
      target = hit;
      let p = parentOf(target);
      while (p && p.nodeType === 1 && p !== doc.body && p !== doc.documentElement && isPointer(p)) { target = p; p = parentOf(p); }
    }
    if (target) {
      const outer = target.parentElement && target.parentElement.closest(SEL);
      if (outer && outer !== target && visible(outer) && ['A', 'BUTTON'].includes(outer.tagName)) target = outer;
    }
  }
  if (!target) return {resolved: false, flags, hit_tag: tag};
  const forms = Array.from(doc.forms);
  const item = itemOf(target, ref, forms);
  const fi = target.form ? forms.indexOf(target.form) : -1;
  const r = target.getBoundingClientRect();
  target.setAttribute(attr, String(ref));
  return {resolved: true, opaque, flags, item, form: fi >= 0 ? formInfoOf(forms[fi], fi) : null,
    pos: [x - (r.left + target.clientLeft), y - (r.top + target.clientTop)], url: location.href,
    fingerprint_facts: {tag: item.tag, type: item.type, name: item.name, href: item.href || '', form_action: item.form_action || ''}};
}
"""

# the element under a CLIENT point of a frame, as a handle (null when none)
DEEP_AT_JS = r"""
([x, y]) => {
""" + COMMON_JS + r"""
  return deepAt(x, y);
}
"""

PAGE_FLAGS_JS = r"""
() => {
""" + COMMON_JS + r"""
  // VISIBLE fields only: a login modal kept hidden in the markup is not a login page
  return {has_password: Array.from(doc.querySelectorAll('input[type=password]')).some(visible),
    has_payment: Array.from(doc.querySelectorAll('input,select')).some(e => isPayField(e) && visible(e)),
    headings: Array.from(doc.querySelectorAll('h1,h2')).filter(visible).slice(0, 8).map(h => clip(h.innerText, 100))};
}
"""

VIEW_JS = r"""
() => ({vw: innerWidth, vh: innerHeight, dpr: devicePixelRatio, sx: scrollX, sy: scrollY})
"""


def fingerprint(el: Dict[str, Any]) -> str:
    """What identifies an element for the «is it still the one that was
    judged?» check: tag, type, accessible name, link target, form action.
    Both scripts compute these with the same helpers (COMMON_JS)."""
    key = [str(el.get(k) or "") for k in ("tag", "type", "name", "href", "form_action")]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:16]
