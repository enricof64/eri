// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail: the one DOM helper of the screens. Everything goes in with `createElement` / `textContent`: there is no template and
 * no `innerHTML`, so a subject, a sender, a rule name or a body can never become markup. `doc` is injected so the node tests
 * drive the screens with a tiny fake DOM.
 */
export function makeEl(doc) {
  const el = (tag, props = {}, ...kids) => {
    const n = doc.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === 'class') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : String(v));
    }
    for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) n.appendChild(typeof c === 'string' ? doc.createTextNode(c) : c);
    return n;
  };
  const clear = n => { while (n.firstChild) n.removeChild(n.firstChild); };
  const icon = name => el('span', { class: 'ms', 'aria-hidden': 'true', text: name });
  return { el, clear, icon };
}

/** The standard states of a screen: loading, empty, error. One place, so every screen says them the same way. */
export function stateBox(h, t, kind, text) {
  if (kind === 'loading') return h.el('div', { class: 'empty', role: 'status' }, h.el('div', { class: 'spinner' }), h.el('span', { class: 'sr-only', text: t('tab.posta.loading') }));
  if (kind === 'error') return h.el('div', { class: 'pm-error', role: 'alert', text });
  return h.el('div', { class: 'empty', text });
}
