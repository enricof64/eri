// SPDX-License-Identifier: AGPL-3.0-only
// Vendored from the owner's design handoff «Second Brain Web» (2026-10-15), orb.js,
// unchanged below this header except for one guard in resize() (2026-11-11,
// marked below): js/chat/inline-cards.js now keeps a message's own <eri-orb>
// node across a streamed chat delta instead of replacing it (bug: that
// replace tore the node's canvas down and restarted its motion from a new
// random phase on every delta). The move still disconnects and reconnects the
// custom element, and connectedCallback() always called resize(); setting
// canvas.width/height even to an unchanged value clears the bitmap per spec,
// which flashed the orb blank for a frame on every delta. Re-vendoring from
// the same handoff should keep this guard. The same <eri-orb> the Android apps
// port (ORB.md). A classic IIFE: importing this module registers the custom
// element once.
// <eri-orb> — ERI's living orb. Port of core/designsystem VoiceOrb.kt (same looks, same palette),
// extended: inner plasma, pointer pull, press swell, tap ripples, time-of-day bias.
// attrs: size, mode (idle|listening|thinking|speaking|error), interactive, rings, nohalo, core (0..1), bias (amber|lilac|aqua)
(function () {
  if (customElements.get('eri-orb')) return;
  const st = document.createElement('style');
  st.textContent = 'eri-orb{display:inline-block;flex:none;line-height:0}';
  document.head.appendChild(st);
  const C = { amber: [244, 184, 96], lilac: [179, 166, 255], aqua: [127, 214, 200], rose: [255, 138, 128] };
  // wobble, calm, spin, think, error, glow, breathHz  (VoiceOrbMotion.look)
  const LOOK = {
    idle: [0.15, 0.025, 14, 0, 0, 0.35, 0.22],
    listening: [1, 0.035, 32, 0, 0, 0.7, 0.35],
    thinking: [0.1, 0.02, 140, 1, 0, 0.6, 0.9],
    speaking: [0.9, 0.04, 55, 0, 0, 0.85, 0.45],
    error: [0, 0.01, 0, 0, 1, 0.45, 0],
  };
  const RM = matchMedia('(prefers-reduced-motion: reduce)');
  const live = new Set();
  let last = 0;
  const step = (dt, rate) => (dt <= 0 ? 0 : Math.min(1, 1 - Math.exp(-rate * dt)));
  const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
  const cl = (v) => Math.max(0, Math.min(1, v));
  const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${cl(a)})`;
  function frame(now) {
    const dt = last ? Math.min(0.1, (now - last) / 1000) : 0;
    last = now;
    live.forEach((o) => { try { o.tick(RM.matches ? 0 : dt); } catch (e) {} });
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  class EriOrb extends HTMLElement {
    static get observedAttributes() { return ['size']; }
    connectedCallback() {
      if (!this.cv) {
        this.cv = document.createElement('canvas');
        this.cv.style.cssText = 'display:block;width:100%;height:100%;pointer-events:none';
        this.appendChild(this.cv);
        this.ctx = this.cv.getContext('2d');
        this.t = Math.random() * 20; this.ang = Math.random() * 360; this.orb = 0; this.lvl = 0;
        this.look = LOOK[this.mode].slice();
        this.p = [0, 0]; this.tp = [0, 0]; this.pr = 0; this.tpr = 0; this.taps = [];
        const pos = (e) => { const r = this.getBoundingClientRect(); this.tp = [((e.clientX - r.left) / r.width - 0.5) * 2, ((e.clientY - r.top) / r.height - 0.5) * 2]; };
        this.addEventListener('pointermove', (e) => { if (this.hasAttribute('interactive')) pos(e); });
        this.addEventListener('pointerdown', (e) => { if (!this.hasAttribute('interactive')) return; pos(e); this.tpr = 1; this.taps.push(0); });
        const up = () => { this.tpr = 0; };
        this.addEventListener('pointerup', up);
        this.addEventListener('pointerleave', () => { up(); this.tp = [0, 0]; });
        this.style.touchAction = 'none';
      }
      this.resize();
      live.add(this);
    }
    disconnectedCallback() { live.delete(this); }
    attributeChangedCallback() { if (this.cv) this.resize(); }
    get mode() { const m = this.getAttribute('mode'); return LOOK[m] ? m : 'idle'; }
    resize() {
      const s = +this.getAttribute('size') || 44;
      this.style.width = s + 'px'; this.style.height = s + 'px';
      this.cv.style.width = s + 'px'; this.cv.style.height = s + 'px';
      const d = Math.min(2.5, window.devicePixelRatio || 1);
      const w = Math.round(s * d), h = Math.round(s * d);
      // 2026-11-11 guard (see header): connectedCallback() calls resize() on
      // every (re)connect, including a reconnect with nothing to resize —
      // setting canvas.width/height clears the bitmap even when unchanged.
      if (this.cv.width === w && this.cv.height === h) { this.d = d; this.S = s; return; }
      this.cv.width = w; this.cv.height = h;
      this.d = d; this.S = s; this.drawn = 0;
    }
    drive() {
      const t = this.t, m = this.mode;
      if (m === 'listening') return cl(0.28 + 0.32 * Math.abs(Math.sin(t * 3.1)) * (0.6 + 0.4 * Math.sin(t * 0.9)) + 0.18 * Math.sin(t * 13) * Math.sin(t * 5.7) + 0.12 * Math.max(0, Math.sin(t * 1.7)));
      if (m === 'speaking') { const syl = Math.pow(Math.max(0, Math.sin(t * 8.5)), 0.6); const phrase = Math.sin(t * 0.7) > -0.55 ? 1 : 0.15; return cl(syl * (0.55 + 0.45 * Math.sin(t * 1.3)) * phrase + 0.08); }
      return 0;
    }
    tick(dt) {
      if (this.S && this.style.maxHeight !== this.S + 'px') { this.style.width = this.S + 'px'; this.style.height = this.S + 'px'; this.style.maxHeight = this.S + 'px'; }
      this.look = mix(this.look, LOOK[this.mode], dt ? step(dt, 6.5) : 1);
      const tg = cl(this.drive() + this.tpr * 0.35);
      this.lvl += (tg - this.lvl) * (dt ? step(dt, tg > this.lvl ? 22 : 5) : 1);
      this.t += dt;
      this.ang = (this.ang + this.look[2] * dt) % 360;
      this.orb = (this.orb + (120 + 160 * this.look[3]) * dt) % 360;
      const k = step(dt, 7);
      this.p = [this.p[0] + (this.tp[0] - this.p[0]) * k, this.p[1] + (this.tp[1] - this.p[1]) * k];
      this.pr += (this.tpr - this.pr) * step(dt, this.tpr > this.pr ? 14 : 4);
      this.taps = this.taps.map((a) => a + dt).filter((a) => a < 1.1);
      this.acc = (this.acc || 0) + dt;
      const calm = this.mode === 'idle' && this.pr < 0.01 && !this.taps.length;
      if (calm && this.drawn && this.acc < 1 / 30) return;
      this.acc = 0; this.drawn = 1;
      this.draw();
    }
    draw() {
      const x = this.ctx, S = this.S, r = S / 2, c = r, lv = this.lvl, t = this.t;
      const [wob, calm, , think, err, glow, bHz] = this.look;
      x.setTransform(this.d, 0, 0, this.d, 0, 0);
      x.clearRect(0, 0, S, S);
      const th = this.closest('[data-theme]');
      const dark = !th || th.getAttribute('data-theme') !== 'light';
      const halo = mix(mix(C.amber, C.lilac, think), C.rose, err);
      const energy = cl(glow * (0.45 + 0.55 * lv) + 0.25 * this.pr);
      if (!this.hasAttribute('nohalo')) {
        const a0 = (dark ? 0.16 : 0.22) + 0.34 * energy;
        const g = x.createRadialGradient(c, c, 0, c, c, r);
        g.addColorStop(0, rgba(halo, a0)); g.addColorStop(0.55, rgba(halo, a0 * 0.35)); g.addColorStop(1, rgba(halo, 0));
        x.fillStyle = g; x.beginPath(); x.arc(c, c, r, 0, 7); x.fill();
      }
      if (this.hasAttribute('rings')) {
        for (let i = 0; i < 2; i++) {
          const ph = (t / 3.6 + i * 0.5) % 1;
          x.strokeStyle = rgba(mix(C.amber, C.lilac, ph), (1 - ph) * (dark ? 0.35 : 0.55));
          x.lineWidth = 1.5; x.beginPath(); x.arc(c, c, r * (0.42 + 0.56 * ph), 0, 7); x.stroke();
        }
      }
      const rip = wob * (0.2 + 0.8 * lv);
      if (rip > 0.03) {
        for (let i = 0; i < 2; i++) {
          const ph = (t * 0.85 + i * 0.5) % 1;
          x.strokeStyle = rgba(halo, (1 - ph) * 0.5 * rip); x.lineWidth = Math.max(1, r * 0.03);
          x.beginPath(); x.arc(c, c, r * (0.58 + 0.4 * ph), 0, 7); x.stroke();
        }
      }
      this.taps.forEach((a) => {
        const k = a / 1.1;
        x.strokeStyle = rgba(halo, (1 - k) * 0.55); x.lineWidth = Math.max(1, r * 0.022);
        x.beginPath(); x.arc(c, c, r * (0.45 + 0.52 * k), 0, 7); x.stroke();
      });
      if (think > 0.01) {
        const oR = r * 0.8; x.lineCap = 'round'; x.lineWidth = Math.max(1.5, r * 0.06);
        [[C.lilac, 0], [C.aqua, 180]].forEach(([col, off]) => {
          const a0 = ((this.orb + off) * Math.PI) / 180, n = 14, sw = (100 * Math.PI) / 180;
          for (let i = 0; i < n; i++) {
            x.strokeStyle = rgba(col, (think * (i + 1)) / n);
            x.beginPath(); x.arc(c, c, oR, a0 + (sw * i) / n, a0 + (sw * (i + 1)) / n + 0.01); x.stroke();
          }
        });
      }
      const core = +this.getAttribute('core') || 0.56;
      const br = 0.035 * Math.sin(2 * Math.PI * bHz * t);
      const base = r * core * (1 + br + 0.12 * lv * wob - 0.07 * think + 0.07 * this.pr);
      const def = calm + wob * 0.17 * lv + 0.04 * this.pr;
      const [px, py] = this.p;
      const pm = Math.min(1, Math.hypot(px, py)), pa = Math.atan2(py, px);
      const cx = c + px * r * 0.04, cy = c + py * r * 0.04;
      const n = 48, pts = [];
      for (let i = 0; i < n; i++) {
        const a = (i * 2 * Math.PI) / n;
        const f = 1 + def * (0.55 * Math.sin(3 * a + 1.7 * t) + 0.3 * Math.sin(5 * a - 2.3 * t + 1.3) + 0.15 * Math.sin(7 * a + 3.1 * t + 2.1)) + 0.09 * pm * Math.cos(a - pa);
        pts.push([cx + base * f * Math.cos(a), cy + base * f * Math.sin(a)]);
      }
      const path = new Path2D();
      const mid = (p, q) => [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];
      const m0 = mid(pts[0], pts[1]);
      path.moveTo(m0[0], m0[1]);
      for (let i = 1; i <= n; i++) { const p = pts[i % n], m = mid(p, pts[(i + 1) % n]); path.quadraticCurveTo(p[0], p[1], m[0], m[1]); }
      path.closePath();
      const tint = (k) => (err > 0.01 ? mix(k, C.rose, err) : k);
      const cols = [C.amber, C.lilac, C.aqua, C.amber].map(tint);
      let fill = rgba(cols[0], 1);
      if (x.createConicGradient) { fill = x.createConicGradient((this.ang * Math.PI) / 180, cx, cy); cols.forEach((k, i) => fill.addColorStop(i / 3, rgba(k, 1))); }
      x.save();
      if (!dark) { x.shadowColor = 'rgba(40,30,70,.20)'; x.shadowBlur = base * 0.55; x.shadowOffsetY = base * 0.14; }
      x.fillStyle = fill; x.fill(path);
      x.restore();
      x.save(); x.clip(path);
      x.globalCompositeOperation = 'screen';
      const bias = C[this.getAttribute('bias')];
      [[C.amber, 0.9, 0], [C.lilac, -0.7, 2.1], [C.aqua, 0.55, 4.2]].forEach(([k, w, ph]) => {
        const a = t * w * (1 + lv * 1.5) + ph;
        const ox = cx + base * 0.5 * Math.cos(a), oy = cy + base * 0.5 * Math.sin(a * 1.3);
        const g = x.createRadialGradient(ox, oy, 0, ox, oy, base * 0.9);
        g.addColorStop(0, rgba(tint(k), 0.38 + (bias === k ? 0.35 : 0))); g.addColorStop(1, rgba(tint(k), 0));
        x.fillStyle = g; x.fillRect(0, 0, S, S);
      });
      x.globalCompositeOperation = 'source-over';
      const hx = cx - base * 0.3, hy = cy - base * 0.35;
      const hl = x.createRadialGradient(hx, hy, 0, hx, hy, base * 0.85);
      hl.addColorStop(0, 'rgba(255,255,255,.5)'); hl.addColorStop(1, 'rgba(255,255,255,0)');
      x.fillStyle = hl; x.fillRect(0, 0, S, S);
      x.restore();
    }
  }
  customElements.define('eri-orb', EriOrb);
})();
