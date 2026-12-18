// SPDX-License-Identifier: MPL-2.0
// A tiny fake DOM for the ERI Mail screens: enough for createElement/textContent/events, and it THROWS on innerHTML (mail text
// must never become markup).
export class Node_ {
  constructor(tag, nodeType = 1) { this.tagName = String(tag).toUpperCase(); this.nodeType = nodeType; this.children = []; this.attrs = {}; this.handlers = {}; this._text = ''; this.className = ''; this.value = ''; this.parent = null; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'value') this.value = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(n) { n.parent = this; this.children.push(n); return n; }
  removeChild(n) { this.children = this.children.filter(c => c !== n); return n; }
  get firstChild() { return this.children[0] || null; }
  addEventListener(type, fn) { (this.handlers[type] ||= []).push(fn); }
  set textContent(v) { this.children = []; this._text = String(v); }
  get textContent() { return this.nodeType === 3 ? this._text : this._text + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { throw new Error('innerHTML was used: ' + String(v).slice(0, 40)); }
  fire(type, ev = {}) { for (const h of this.handlers[type] || []) h({ target: this, currentTarget: this, preventDefault() {}, ...ev }); }
}
export const all = (n, pred, out = []) => { if (pred(n)) out.push(n); n.children.forEach(c => all(c, pred, out)); return out; };
export const byTag = (n, tag) => all(n, x => x.nodeType === 1 && x.tagName === tag.toUpperCase());
export const byText = (n, text) => all(n, x => x.nodeType === 1 && x.tagName === 'BUTTON' && x.textContent.trim() === text);
export const byClass = (n, cls) => all(n, x => x.nodeType === 1 && (` ${x.className} `).includes(` ${cls} `));
export function fakeDom() {
  const timers = [];
  const doc = { hidden: false, createElement: t => new Node_(t), createTextNode: s => { const n = new Node_('#text', 3); n._text = String(s); return n; }, addEventListener() {}, removeEventListener() {} };
  const win = { setTimeout: (fn, ms) => { timers.push([fn, ms]); return timers.length; }, clearTimeout() {}, setInterval: () => 1, clearInterval() {}, confirm: () => true, navigator: {} };
  return { doc, win, timers };
}
export const tick = () => new Promise(r => setTimeout(r, 0));
