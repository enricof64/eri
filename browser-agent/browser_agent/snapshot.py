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

# Helpers shared by both scripts, so that the element facts (and so the
# fingerprint) are computed the same way when judged and when executed.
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
    if (!n) n = el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || '';
    return clip(n, 120);
  };
"""

SNAPSHOT_JS = r"""
(args) => {
  const {attr, start, maxEls, textChars, textOffset, find} = args;
""" + COMMON_JS + r"""
  for (const el of doc.querySelectorAll('[' + attr + ']')) el.removeAttribute(attr);
  const SEL = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],' +
    '[role=checkbox],[role=radio],[role=switch],[role=tab],[role=menuitem],[role=option],' +
    '[role=combobox],[role=textbox],[role=searchbox],[contenteditable=""],[contenteditable=true],' +
    '[onclick]';
  const PAY_RX = /(^|[-_ ])(cc|card|carta|cvv|cvc|csc|iban|bic|swift|expiry|scadenza|cardnumber|ccnumber)([-_ ]|$)/i;
  const isPayField = el => {
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (ac.startsWith('cc-')) return true;
    return PAY_RX.test(el.getAttribute('name') || '') || PAY_RX.test(el.id || '');
  };
  const forms = Array.from(doc.forms);
  const formInfo = forms.map((f, i) => {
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
  });
  const all = Array.from(doc.querySelectorAll(SEL));
  const els = [];
  let total = 0, n = start;
  const findRx = find ? String(find).toLowerCase() : '';
  for (const el of all) {
    if (el.tagName === 'INPUT' && (el.type || '').toLowerCase() === 'hidden') continue;
    if (!visible(el)) continue;
    if (el.closest('[aria-hidden=true]')) continue;
    // a link wrapping a button (or the reverse): keep the outer one only
    const outer = el.parentElement && el.parentElement.closest(SEL);
    if (outer && outer !== el && visible(outer) && ['A', 'BUTTON'].includes(outer.tagName)) continue;
    total++;
    const role = implicitRole(el);
    const name = nameOf(el);
    if (findRx && !(name.toLowerCase().includes(findRx) || role.includes(findRx))) continue;
    if (els.length >= maxEls) continue;
    const t = el.tagName.toLowerCase();
    const ty = t === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : (t === 'button' ? (el.getAttribute('type') || 'submit').toLowerCase() : '');
    const r = el.getBoundingClientRect();
    const dlg = el.closest('dialog,[role=dialog],[role=alertdialog],[aria-modal=true]');
    const banner = el.closest('[id*=cookie i],[class*=cookie i],[id*=consent i],[class*=consent i],[id*=gdpr i],[class*=gdpr i]');
    el.setAttribute(attr, String(n));
    const item = {ref: n, tag: t, role, type: ty, name,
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
    if (isPayField(el)) item.payment = true;
    const ac = el.getAttribute('autocomplete'); if (ac) item.autocomplete = clip(ac, 30);
    const nm = el.getAttribute('name'); if (nm) item.field = clip(nm, 40);
    if (dlg) item.dialog = clip(dlg.getAttribute('aria-label') || dlg.innerText, 160);
    if (banner) item.banner = true;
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
  return {url: location.href, title: clip(doc.title, 150), elements: els, next: n, total, forms: formInfo,
    headings: heads, text, text_total: textTotal, text_offset: textOffset,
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
  const el = doc.querySelector('[' + attr + '="' + ref + '"]');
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
  const el = document.querySelector('[' + attr + '="' + ref + '"]');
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


def fingerprint(el: Dict[str, Any]) -> str:
    """What identifies an element for the «is it still the one that was
    judged?» check: tag, type, accessible name, link target, form action.
    Both scripts compute these with the same helpers (COMMON_JS)."""
    key = [str(el.get(k) or "") for k in ("tag", "type", "name", "href", "form_action")]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:16]
