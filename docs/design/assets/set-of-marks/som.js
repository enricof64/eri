// Set-of-Marks collector: runs inside ONE frame (Playwright frame.evaluate).
// Finds interactive things the way a person would see them (native controls, ARIA roles, tabindex,
// listeners that show up as cursor:pointer, open shadow roots), keeps only the visible, unoccluded
// ones, and returns for each a bbox, a safe click point (a point that really hits it) and a tag attribute
// (data-som-<random>=<n>) so the number can be resolved back to the element.
(args) => {
  const {attr, start} = args;
  const INTERACTIVE = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],' +
    '[role=checkbox],[role=radio],[role=switch],[role=tab],[role=menuitem],[role=option],[role=combobox],' +
    '[role=textbox],[contenteditable=""],[contenteditable=true],[tabindex]:not([tabindex="-1"]),[onclick]';
  const all = [];
  const walk = root => { for (const el of root.querySelectorAll('*')) { all.push(el); if (el.shadowRoot) walk(el.shadowRoot); } };
  walk(document);
  for (const el of all) if (el.hasAttribute && el.hasAttribute(attr)) el.removeAttribute(attr);
  const deepAt = (x, y) => { let e = document.elementFromPoint(x, y);
    while (e && e.shadowRoot) { const i = e.shadowRoot.elementFromPoint(x, y); if (!i || i === e) break; e = i; } return e; };
  const inside = (el, hit) => { for (let n = hit; n; n = n.parentNode || n.host) if (n === el) return true; return false; };
  const pointer = el => getComputedStyle(el).cursor === 'pointer';
  const name = el => (el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('title') ||
    el.getAttribute('alt') || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 50);
  const out = []; let n = start;
  const VW = innerWidth, VH = innerHeight;
  for (const el of all) {
    const native = el.matches && el.matches(INTERACTIVE);
    let ptr = false;
    if (!native && pointer(el)) { const p = el.parentElement || (el.getRootNode() && el.getRootNode().host);
      ptr = !(p && pointer(p)); }                       // outermost element of a pointer chain only
    if (!native && !ptr) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4 || r.right < 0 || r.bottom < 0 || r.left > VW || r.top > VH) continue;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none' || Number(s.opacity) < 0.05) continue;
    const x0 = Math.max(0, r.left), y0 = Math.max(0, r.top), x1 = Math.min(VW - 1, r.right), y1 = Math.min(VH - 1, r.bottom);
    if (x1 - x0 < 2 || y1 - y0 < 2) continue;
    const ok = []; const K = 5;
    for (let i = 0; i < K; i++) for (let j = 0; j < K; j++) {
      const x = x0 + (x1 - x0) * (i + 0.5) / K, y = y0 + (y1 - y0) * (j + 0.5) / K;
      const h = deepAt(x, y); if (h && inside(el, h)) ok.push([x, y]);
    }
    if (!ok.length) continue;                            // fully covered or clipped: not a mark
    const cx = ok.reduce((a, p) => a + p[0], 0) / ok.length, cy = ok.reduce((a, p) => a + p[1], 0) / ok.length;
    ok.sort((a, b) => (a[0]-cx)**2 + (a[1]-cy)**2 - (b[0]-cx)**2 - (b[1]-cy)**2);
    out.push({el, bbox: [x0, y0, x1 - x0, y1 - y0], pt: ok[0], frac: ok.length / (K * K), tag: el.tagName.toLowerCase(), name: name(el)});
  }
  // a wrapper and its child with nearly the same box are one thing: keep the inner (the one that gets the click)
  const iou = (a, b) => { const ix = Math.max(0, Math.min(a[0]+a[2], b[0]+b[2]) - Math.max(a[0], b[0])),
    iy = Math.max(0, Math.min(a[1]+a[3], b[1]+b[3]) - Math.max(a[1], b[1])); const i = ix * iy;
    return i / (a[2]*a[3] + b[2]*b[3] - i); };
  const kept = out.filter((m, i) => !out.some((o, j) => j > i && o !== m && iou(o.bbox, m.bbox) > 0.9 && inside(m.el, o.el)));
  const items = [];
  for (const m of kept) { m.el.setAttribute(attr, String(n));
    items.push({n, bbox: m.bbox, pt: m.pt, frac: +m.frac.toFixed(2), tag: m.tag, name: m.name}); n++; }
  const canvases = Array.from(document.querySelectorAll('canvas')).map(c => c.getBoundingClientRect())
    .filter(r => r.width * r.height > 0.25 * VW * VH).map(r => [r.left, r.top, r.width, r.height]);
  return {items, next: n, canvases, vw: VW, vh: VH};
}
