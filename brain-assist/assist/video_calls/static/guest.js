// SPDX-License-Identifier: MPL-2.0
// Guest/host page of a video call. No framework, no build step. Text goes through textContent only.
// The link token (?t=) and the E2EE key (#fragment) are read once, removed from the address bar and kept in this tab's
// sessionStorage so a reload works. The key is never sent anywhere (the host's record button is the one deliberate exception).
(function () {
  'use strict';
  var LK = window.LivekitClient;
  var app = document.getElementById('app');
  var T = {};
  try { T = JSON.parse(document.getElementById('i18n').textContent); } catch (e) { T = {}; }
  var callId = (location.pathname.match(/\/c\/(vc_[0-9a-f]{20})/) || [])[1] || '';
  var SK = 'eri.vc.' + callId;
  var token = '', key = '';
  var room = null, session = null, state = { audioOnly: false, lowBw: false, mic: true, cam: true };

  function tr(k, n) { var s = T[k] || k; return n === undefined ? s : s.replace('{n}', String(n)); }
  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (a) { e.setAttribute(a, attrs[a]); });
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function clear() { while (app.firstChild) app.removeChild(app.firstChild); }
  function store(get, v) {
    try { if (get) return JSON.parse(sessionStorage.getItem(SK) || '{}'); sessionStorage.setItem(SK, JSON.stringify(v)); } catch (e) { /* storage blocked */ }
    return {};
  }

  // 1. read the link once, then take it out of the address bar
  (function readLink() {
    var q = new URLSearchParams(location.search), h = location.hash.replace(/^#/, '');
    var saved = store(true);
    token = q.get('t') || saved.t || '';
    key = h || saved.k || '';
    if (q.get('t') || h) { store(false, { t: token, k: key, n: saved.n || '' }); history.replaceState(null, '', location.pathname); }
  })();

  function message(textKey, isErr, withReload) {
    clear();
    var c = el('div', { 'class': 'vc-card', role: isErr ? 'alert' : 'status' });
    c.appendChild(el('p', { 'class': 'vc-msg' + (isErr ? ' err' : '') }, tr(textKey)));
    if (withReload) { var b = el('button', { type: 'button', 'class': 'primary' }, tr('rejoin')); b.onclick = showJoin; c.appendChild(b); }
    app.appendChild(c);
  }
  var ERR = { 'call.link_invalid': 'invalid', 'call.ended': 'ended', 'call.replaced': 'replaced', 'call.password_wrong': 'e_password',
              'call.rate_limited': 'e_rate', 'call.full': 'e_full', 'call.denied': 'denied', 'call.killed': 'e_unavailable',
              'call.unavailable': 'e_unavailable' };

  function post(path, body) {
    return fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), credentials: 'omit', referrerPolicy: 'no-referrer' })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { return { status: r.status, body: j }; }); });
  }

  // 2. join form
  function showJoin(needPassword) {
    clear();
    var saved = store(true);
    var c = el('form', { 'class': 'vc-card', novalidate: '' });
    c.appendChild(el('h1', {}, tr('join_h')));
    var l1 = el('label', {}, tr('name_label')), name = el('input', { type: 'text', autocomplete: 'nickname', maxlength: '40' });
    name.value = saved.n || ''; l1.appendChild(name); c.appendChild(l1);
    var pw = null;
    if (needPassword === true) {
      var l2 = el('label', {}, tr('password_label')); pw = el('input', { type: 'password', autocomplete: 'off', maxlength: '128' });
      l2.appendChild(pw); c.appendChild(l2);
    }
    var err = el('p', { 'class': 'vc-msg err', role: 'alert' }); c.appendChild(err);
    var row = el('div', { 'class': 'vc-row' });
    var go = el('button', { type: 'submit', 'class': 'primary' }, tr('join'));
    var ao = el('button', { type: 'button' }, tr('join_audio'));
    row.appendChild(go); row.appendChild(ao); c.appendChild(row);
    c.appendChild(el('p', { 'class': 'vc-badge' }, tr('e2ee_note_' + (key ? 'on' : 'off'))));
    app.appendChild(c);
    (pw || name).focus();
    function start(audioOnly) {
      state.audioOnly = !!audioOnly;
      var n = name.value.trim().slice(0, 40);
      var s = store(true); s.n = n; s.t = token; s.k = key; store(false, s);
      err.textContent = '';
      attempt({ t: token, name: n, password: pw ? pw.value : '', wait_id: '' }, function (msg, needPw) {
        if (needPw) return showJoin(true);
        err.textContent = tr(msg);
      });
    }
    c.addEventListener('submit', function (ev) { ev.preventDefault(); start(false); });
    ao.onclick = function () { start(true); };
  }

  function attempt(body, fail) {
    post('/c/api/join', body).then(function (r) {
      if (r.status === 200) return connect(r.body);
      if (r.status === 202) return waiting(body, r.body.wait_id);
      var code = (r.body.error || {}).code || '';
      if (code === 'call.password_required') return fail('', true);
      if (code === 'call.ended' || code === 'call.link_invalid' || code === 'call.replaced') return message(ERR[code], true);
      fail(ERR[code] || 'e_generic');
    }).catch(function () { fail('e_generic'); });
  }

  function waiting(body, waitId) {
    message('waiting', false);
    var timer = setInterval(function () {
      post('/c/api/join', { t: body.t, name: body.name, password: body.password, wait_id: waitId }).then(function (r) {
        if (r.status === 202) return;
        clearInterval(timer);
        if (r.status === 200) return connect(r.body);
        message(ERR[(r.body.error || {}).code] || 'e_generic', true);
      }).catch(function () { /* keep waiting */ });
    }, 3000);
  }

  // 3. the call
  function supported() {
    return !!(LK && window.RTCPeerConnection && navigator.mediaDevices && window.Worker && window.crypto && crypto.subtle);
  }

  function connect(s) {
    session = s;
    if (s.e2ee && !key) return message('incomplete', true);
    if (!supported()) return message('e_browser', true);
    message('connecting', false);
    var opts = { adaptiveStream: true, dynacast: true,
                 videoCaptureDefaults: { resolution: LK.VideoPresets.h360 },
                 publishDefaults: { simulcast: true, dtx: true, red: true, videoSimulcastLayers: [LK.VideoPresets.h180] } };
    var kp = null;
    if (s.e2ee) {
      kp = new LK.ExternalE2EEKeyProvider();
      opts.encryption = { keyProvider: kp, worker: new Worker('/c/static/vendor/livekit-client.e2ee.worker.js') };
    }
    room = new LK.Room(opts);
    var chain = Promise.resolve();
    if (kp) chain = kp.setKey(key);
    chain.then(function () { return room.connect(s.url, s.token); })
      .then(function () { return kp ? room.setE2EEEnabled(true) : null; })
      .then(function () { drawCall(); return enableMedia(); })
      .catch(function () { cleanup(); message('e_generic', true, true); });
  }

  function enableMedia() {
    var lp = room.localParticipant;
    return lp.setMicrophoneEnabled(true).then(function () { state.mic = true; }, function () { state.mic = false; mediaErr(); })
      .then(function () { if (state.audioOnly) { state.cam = false; return; } return camera(true); })
      .then(refreshButtons);
  }
  function mediaErr() { var b = document.getElementById('vc-err'); if (b) b.textContent = tr('e_media'); }
  function camera(on) {
    var opts = state.lowBw ? { resolution: { width: 640, height: 360, frameRate: 15 } } : undefined;
    var pub = state.lowBw ? { videoEncoding: { maxBitrate: 300000, maxFramerate: 15 } } : undefined;
    return room.localParticipant.setCameraEnabled(on, opts, pub).then(function () { state.cam = on; }, function () { state.cam = false; if (on) mediaErr(); });
  }

  var grid, count, recBox, btns = {};
  function drawCall() {
    clear();
    var top = el('div', { 'class': 'vc-bar' });
    top.appendChild(el('h1', {}, session.title || tr('page_title')));
    top.appendChild(el('span', { 'class': 'vc-badge' }, session.e2ee ? tr('e2ee_on') : tr('e2ee_off')));
    app.appendChild(top);
    recBox = el('div', { role: 'status' }); app.appendChild(recBox);
    count = el('p', { 'class': 'vc-badge', id: 'vc-count' }); app.appendChild(count);
    app.appendChild(el('p', { 'class': 'vc-msg err', id: 'vc-err', role: 'alert' }));
    grid = el('div', { 'class': 'vc-grid' }); app.appendChild(grid);
    var bar = el('div', { 'class': 'vc-controls vc-row' });
    function mk(id, onclick, cls) { var b = el('button', { type: 'button', 'class': cls || '' }); b.onclick = onclick; btns[id] = b; bar.appendChild(b); }
    mk('mic', function () { state.mic = !state.mic; room.localParticipant.setMicrophoneEnabled(state.mic).then(refreshButtons); });
    mk('cam', function () { camera(!state.cam).then(function () { if (state.cam) state.audioOnly = false; refreshButtons(); }); });
    mk('ao', function () { state.audioOnly = !state.audioOnly; if (state.audioOnly) camera(false); applyQuality(); refreshButtons(); });
    mk('bw', function () { state.lowBw = !state.lowBw; applyQuality(); refreshButtons(); });
    if (session.role === 'host' && session.recording_allowed) mk('rec', toggleRecording);
    mk('leave', function () { cleanup(); message('left', false, true); }, 'danger');
    app.appendChild(bar);
    wire();
    refreshButtons();
    showRecording(session.recording);
  }

  function refreshButtons() {
    if (!btns.mic) return;
    function set(id, label, pressed) { var b = btns[id]; if (!b) return; b.textContent = label; if (pressed !== undefined) b.setAttribute('aria-pressed', String(pressed)); }
    set('mic', state.mic ? tr('mic_on') : tr('mic_off'));
    set('cam', state.cam ? tr('cam_on') : tr('cam_off'));
    set('ao', tr('audio_only'), state.audioOnly);
    set('bw', tr('low_bw'), state.lowBw);
    set('rec', recording ? tr('rec_stop') : tr('rec_start'), recording);
    set('leave', tr('leave'));
  }

  function applyQuality() {
    if (!room) return;
    var q = (state.lowBw || state.audioOnly) ? LK.VideoQuality.LOW : LK.VideoQuality.HIGH;
    room.remoteParticipants.forEach(function (p) {
      p.trackPublications.forEach(function (pub) {
        if (pub.kind === 'video') { if (state.audioOnly) pub.setSubscribed(false); else { pub.setSubscribed(true); pub.setVideoQuality(q); } }
      });
    });
  }

  var recording = false;
  function showRecording(on) {
    recording = !!on;
    while (recBox && recBox.firstChild) recBox.removeChild(recBox.firstChild);
    if (recording && recBox) recBox.appendChild(el('p', { 'class': 'vc-rec' }, tr('recording')));
    refreshButtons();
  }
  function toggleRecording() {
    var body = { t: token, action: recording ? 'stop' : 'start' };
    if (!recording && session.e2ee) body.e2ee_key = key;
    post('/c/api/recording', body).then(function (r) {
      if (r.status === 200) showRecording(r.body.recording_state === 'recording');
      else { var b = document.getElementById('vc-err'); if (b) b.textContent = tr('e_generic'); }
    });
  }

  var tiles = {};
  function tile(p) {
    if (tiles[p.identity]) return tiles[p.identity];
    var t = el('div', { 'class': 'vc-tile' }); t.appendChild(el('span', { 'class': 'who' }, p.isLocal ? tr('you') : (p.name || p.identity)));
    grid.appendChild(t); tiles[p.identity] = t; return t;
  }
  function untile(p) { if (tiles[p.identity]) { tiles[p.identity].remove(); delete tiles[p.identity]; } updateCount(); }
  function updateCount() {
    if (!count) return;
    var n = room.remoteParticipants.size + 1;
    count.textContent = n > 1 ? tr('count', n) : tr('alone');
  }
  function wire() {
    var E = LK.RoomEvent;
    tile(room.localParticipant); updateCount();
    room.on(E.LocalTrackPublished, function (pub) { if (pub.kind === 'video' && pub.track) { var v = pub.track.attach(); v.muted = true; v.setAttribute('aria-hidden', 'true'); tile(room.localParticipant).appendChild(v); } });
    room.on(E.LocalTrackUnpublished, function (pub) { if (pub.track) pub.track.detach().forEach(function (v) { v.remove(); }); });
    room.on(E.ParticipantConnected, function (p) { tile(p); updateCount(); });
    room.on(E.ParticipantDisconnected, untile);
    room.on(E.TrackSubscribed, function (track, pub, p) {
      var node = track.attach();
      if (track.kind === 'video') tile(p).appendChild(node); else { node.hidden = true; document.body.appendChild(node); }
    });
    room.on(E.TrackUnsubscribed, function (track) { track.detach().forEach(function (n) { n.remove(); }); });
    room.on(E.RoomMetadataChanged, function (md) { try { showRecording(!!JSON.parse(md || '{}').rec); } catch (e) { /* ignore */ } });
    room.on(E.Reconnecting, function () { var b = document.getElementById('vc-err'); if (b) b.textContent = tr('reconnecting'); });
    room.on(E.Reconnected, function () { var b = document.getElementById('vc-err'); if (b) b.textContent = ''; });
    room.on(E.ConnectionQualityChanged, function (qual, p) {
      if (p.isLocal && (qual === 'poor' || qual === 'lost') && !state.audioOnly) { var b = document.getElementById('vc-err'); if (b) b.textContent = tr('network_bad'); }
    });
    room.on(E.Disconnected, function () { if (room) { cleanup(); message('ended', true, true); } });
  }

  function cleanup() {
    tiles = {}; btns = {};
    if (room) { var r = room; room = null; try { r.disconnect(); } catch (e) { /* closing */ } }
  }

  if (!callId || !token) message('invalid', true); else showJoin(false);
})();
