// SPDX-License-Identifier: MPL-2.0
// ERI Booking: the slot picker, the form and the proof of work. No dependency, no third party, same origin.
// Everything the page needs arrives in `data-config` (strings included); nothing is built from untrusted text as markup (text nodes only).
(function () {
  'use strict';

  // ── SHA-256 with a midstate, synchronous (WebCrypto is async and absent on plain-http pages) ──
  var K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01,
    0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
    0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08,
    0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]);
  var W = new Uint32Array(64);

  function compress(H, w16) {
    var i, a, b, c, d, e, f, g, h, t1, t2, x, y;
    for (i = 0; i < 16; i++) W[i] = w16[i];
    for (i = 16; i < 64; i++) {
      x = W[i - 15]; y = W[i - 2];
      W[i] = (((y >>> 17) | (y << 15)) ^ ((y >>> 19) | (y << 13)) ^ (y >>> 10)) + W[i - 7] +
        (((x >>> 7) | (x << 25)) ^ ((x >>> 18) | (x << 14)) ^ (x >>> 3)) + W[i - 16] | 0;
    }
    a = H[0]; b = H[1]; c = H[2]; d = H[3]; e = H[4]; f = H[5]; g = H[6]; h = H[7];
    for (i = 0; i < 64; i++) {
      t1 = h + (((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7))) + ((e & f) ^ (~e & g)) + K[i] + W[i] | 0;
      t2 = (((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10))) + ((a & b) ^ (a & c) ^ (b & c)) | 0;
      h = g; g = f; f = e; e = d + t1 | 0; d = c; c = b; b = a; a = t1 + t2 | 0;
    }
    H[0] = H[0] + a | 0; H[1] = H[1] + b | 0; H[2] = H[2] + c | 0; H[3] = H[3] + d | 0;
    H[4] = H[4] + e | 0; H[5] = H[5] + f | 0; H[6] = H[6] + g | 0; H[7] = H[7] + h | 0;
  }

  function bytesOf(s) { var o = new Uint8Array(s.length); for (var i = 0; i < s.length; i++) o[i] = s.charCodeAt(i) & 0xff; return o; }

  // leading zero bits of sha256(prefix + digits(n)); `prefix` is ASCII
  function makeHasher(prefix) {
    var p = bytesOf(prefix), full = p.length >> 6, H0 = new Int32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]);
    var w = new Uint32Array(16), i, j;
    for (i = 0; i < full; i++) { for (j = 0; j < 16; j++) w[j] = (p[i * 64 + j * 4] << 24) | (p[i * 64 + j * 4 + 1] << 16) | (p[i * 64 + j * 4 + 2] << 8) | p[i * 64 + j * 4 + 3]; compress(H0, w); }
    var rest = p.subarray(full * 64), H = new Int32Array(8), buf = new Uint8Array(128), tailLen;
    return function (n) {
      var digits = String(n), len = rest.length + digits.length, total = full * 64 + len, blocks = (len + 9 > 64) ? 2 : 1, k;
      buf.fill(0, 0, blocks * 64);
      buf.set(rest, 0);
      for (k = 0; k < digits.length; k++) buf[rest.length + k] = digits.charCodeAt(k);
      buf[len] = 0x80;
      var bits = total * 8, end = blocks * 64;
      buf[end - 4] = (bits >>> 24) & 255; buf[end - 3] = (bits >>> 16) & 255; buf[end - 2] = (bits >>> 8) & 255; buf[end - 1] = bits & 255;
      buf[end - 8] = 0; // total < 2^29 bytes here, the high word stays zero
      for (k = 0; k < 8; k++) H[k] = H0[k];
      for (var b = 0; b < blocks; b++) { for (j = 0; j < 16; j++) w[j] = (buf[b * 64 + j * 4] << 24) | (buf[b * 64 + j * 4 + 1] << 16) | (buf[b * 64 + j * 4 + 2] << 8) | buf[b * 64 + j * 4 + 3]; compress(H, w); }
      var z = 0, word;
      for (k = 0; k < 8; k++) { word = H[k] >>> 0; if (word === 0) { z += 32; continue; } z += Math.clz32(word); break; }
      return z;
    };
  }

  // find n with leading_zero_bits(sha256(challenge + ":" + n)) >= bits; yields to the page every ~20 ms
  function solve(challenge, bits, done) {
    if (!bits) return done(0);
    var h = makeHasher(challenge + ':'), n = 0;
    (function step() {
      var t = Date.now();
      while (Date.now() - t < 20) { if (h(n) >= bits) return done(n); n++; }
      setTimeout(step, 0);
    })();
  }

  // ── small DOM helpers ──
  function el(tag, attrs, kids) {
    var e = document.createElement(tag), k;
    for (k in (attrs || {})) { if (k === 'text') e.textContent = attrs[k]; else if (k === 'class') e.className = attrs[k]; else e.setAttribute(k, attrs[k]); }
    (kids || []).forEach(function (c) { e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return e;
  }
  function jget(url) { return fetch(url, { headers: { Accept: 'application/json' } }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, status: r.status, body: j }; }); }); }
  function jpost(url, data) { return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(data) }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, status: r.status, body: j }; }); }); }
  function rnd() { var a = new Uint8Array(16); (window.crypto || window.msCrypto).getRandomValues(a); return Array.prototype.map.call(a, function (x) { return ('0' + x.toString(16)).slice(-2); }).join(''); }
  function errText(S, r) {
    var code = r && r.body && r.body.error && r.body.error.code;
    if (code === 'booking.slot_taken') return S.e_taken;
    if (code === 'booking.unavailable') return S.e_later;
    if (code === 'booking.rate_limited' || r.status === 429) return S.e_rate;
    if (code === 'booking.invalid' || code === 'booking.challenge') return S.e_invalid;
    return S.e_generic;
  }

  // ── slot list grouped by day in the visitor's zone ──
  function fmtDay(iso, tz, lang) { return new Intl.DateTimeFormat(lang, { timeZone: tz, weekday: 'short', day: 'numeric', month: 'short' }).format(new Date(iso)); }
  function dayKey(iso, tz) { return new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(iso)); }
  function fmtTime(iso, tz, lang) { return new Intl.DateTimeFormat(lang, { timeZone: tz, hour: '2-digit', minute: '2-digit' }).format(new Date(iso)); }
  function myTz() { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; } catch (e) { return 'UTC'; } }

  function picker(root, cfg, onPick, opts) {
    var S = cfg.strings, tz = myTz(), all = [], from = null;
    var tzLine = el('p', { class: 'tz' });
    var days = el('div', { class: 'days' }), times = el('div', { class: 'times' }), status = el('p', { class: 'status', role: 'status' });
    var more = el('button', { type: 'button', class: 'btn ghost', text: S.next });
    root.appendChild(tzLine); root.appendChild(status); root.appendChild(days); root.appendChild(times); root.appendChild(more);
    tzLine.textContent = S.tz_note + ' ' + tz;
    function groups() {
      var g = {}, order = [];
      all.forEach(function (s) { var k = dayKey(s, tz); if (!g[k]) { g[k] = []; order.push(k); } g[k].push(s); });
      return { g: g, order: order };
    }
    var sel = null;
    function draw() {
      var G = groups();
      days.textContent = ''; times.textContent = '';
      if (!G.order.length) { status.textContent = S.no_slots; return; }
      status.textContent = '';
      if (!sel || !G.g[sel]) sel = G.order[0];
      G.order.forEach(function (k) {
        var b = el('button', { type: 'button', class: 'chip' + (k === sel ? ' on' : ''), text: fmtDay(G.g[k][0], tz, cfg.lang) });
        b.addEventListener('click', function () { sel = k; draw(); });
        days.appendChild(b);
      });
      times.appendChild(el('h3', { text: S.pick_time }));
      G.g[sel].forEach(function (s) {
        var b = el('button', { type: 'button', class: 'chip time', text: fmtTime(s, tz, cfg.lang) });
        b.addEventListener('click', function () { onPick(s, tz); });
        times.appendChild(b);
      });
    }
    function nextDay(iso) { var d = new Date(Date.parse(iso + 'T00:00:00Z') + 86400000); return d.toISOString().slice(0, 10); }
    function load() {
      status.textContent = S.loading;
      var q = from ? '?from=' + from : '';
      jget(cfg.api + '/slots' + q).then(function (r) {
        if (!r.ok) { status.textContent = errText(S, r); return; }
        var have = {}; all.forEach(function (s) { have[s] = 1; });
        r.body.slots.forEach(function (s) { if (!have[s]) all.push(s); });
        all.sort();
        from = nextDay(r.body.to);
        draw();
      }).catch(function () { status.textContent = S.e_later; });
    }
    more.addEventListener('click', load);
    load();
  }

  // ── the booking form ──
  function form(root, cfg, slot, tz, back) {
    var S = cfg.strings;
    root.textContent = '';
    var nameI = el('input', { type: 'text', name: 'name', required: 'required', maxlength: '80', autocomplete: 'name' });
    var mailI = el('input', { type: 'email', name: 'email', required: 'required', maxlength: '254', autocomplete: 'email' });
    var noteI = el('textarea', { name: 'note', maxlength: '1000', rows: '3' });
    var hp = el('input', { type: 'text', name: 'website', tabindex: '-1', autocomplete: 'off', 'aria-hidden': 'true' });
    var hpWrap = el('div', { class: 'hp', 'aria-hidden': 'true' }, [hp]);
    var qs = (cfg.questions || []).map(function (q) { var i = el('input', { type: 'text', maxlength: '500' }); if (q.required) i.required = true; return { q: q, input: i }; });
    var submit = el('button', { type: 'submit', class: 'btn primary', text: cfg.mode === 'auto' ? S.submit_auto : S.submit_manual });
    var msg = el('p', { class: 'status', role: 'status' });
    var f = el('form', { class: 'bkform' }, [
      el('h3', { text: fmtDay(slot, tz, cfg.lang) + ', ' + fmtTime(slot, tz, cfg.lang) }),
      el('label', {}, [S.f_name, nameI]), el('label', {}, [S.f_email, mailI]),
    ].concat(qs.map(function (x) { return el('label', {}, [x.q.label, x.input]); }),
      [el('label', {}, [S.f_note, noteI]), hpWrap, submit, msg, el('button', { type: 'button', class: 'btn ghost', text: S.prev })]));
    root.appendChild(f);
    f.lastChild.addEventListener('click', back);
    var chal = null, sol = null, ready = false, idem = rnd(), started = Date.now();
    submit.disabled = true; msg.textContent = S.human_check;
    jget(cfg.api + '/challenge').then(function (r) {
      if (!r.ok) { msg.textContent = errText(S, r); return; }
      chal = r.body;
      solve(chal.challenge, chal.bits, function (n) {
        sol = n;
        var wait = Math.max(0, (chal.min_wait_s || 3) * 1000 + 300 - (Date.now() - started));
        setTimeout(function () { ready = true; submit.disabled = false; msg.textContent = ''; }, wait);
      });
    }).catch(function () { msg.textContent = S.e_later; });
    f.addEventListener('submit', function (ev) {
      ev.preventDefault();
      if (!ready) return;
      submit.disabled = true; msg.textContent = S.loading;
      var answers = {}; qs.forEach(function (x) { answers[x.q.id] = x.input.value; });
      var payload = { start: slot, name: nameI.value, email: mailI.value, note: noteI.value, answers: answers, tz: tz, lang: cfg.lang,
        idem_key: idem, challenge: chal.challenge, counter: sol, website: hp.value, invite: cfg.invite || '' };
      jpost(cfg.api + '/book', payload).then(function (r) {
        if (r.ok && r.body.manage_url) { location.assign(r.body.manage_url); return; }
        if (r.ok) { f.textContent = S.done; return; }
        msg.textContent = errText(S, r); submit.disabled = false;
        if (r.body && r.body.error && r.body.error.code === 'booking.challenge') { ready = false; }
      }).catch(function () { msg.textContent = S.e_later; submit.disabled = false; });
    });
  }

  function init() {
    var app = document.getElementById('bk-app');
    if (app) {
      var cfg = JSON.parse(app.getAttribute('data-config'));
      var S = cfg.strings;
      app.textContent = '';
      var slotsBox = el('div', {}), formBox = el('div', {});
      app.appendChild(slotsBox); app.appendChild(formBox);
      picker(slotsBox, cfg, function (slot, tz) { slotsBox.hidden = true; form(formBox, cfg, slot, tz, function () { formBox.textContent = ''; slotsBox.hidden = false; }); });
    }
    var rs = document.getElementById('bk-resched');
    if (rs) {
      var rc = { api: rs.getAttribute('data-api'), lang: rs.getAttribute('data-lang'), strings: JSON.parse(rs.getAttribute('data-strings')) };
      var tok = rs.getAttribute('data-token'), msg2 = el('p', { class: 'status', role: 'status' });
      rs.appendChild(el('h3', { text: rc.strings.pick_time })); rs.appendChild(msg2);
      picker(rs, rc, function (slot) {
        jpost('/b/api/m/' + tok + '/reschedule', { start: slot }).then(function (r) {
          if (r.ok) location.assign(r.body.manage_url); else msg2.textContent = errText(rc.strings, r);
        });
      });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
  window.__bkSolve = solve;
})();
