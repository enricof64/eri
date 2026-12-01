// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Push-to-toggle dictation for the chat composer's mic button (parity with
 * the Android app's `DictationButton`/`rememberChatDictation` in `ui/Composer.kt`):
 * tap to record, tap again to stop and transcribe, then the caller inserts
 * the text into the draft (js/chat/composer.js's `insertDictation`).
 *
 * Same server call as the full-screen voice chat overlay (js/voice-chat.js:
 * `POST /voice/v1/audio/transcriptions`, same MediaRecorder mime negotiation)
 * — brain-assist's own Whisper STT, never the browser's Web Speech API: this
 * project never sends voice to a third party.
 */
export class DictationRecorder {
  constructor({ onState, onText, onError } = {}) {
    this.onState = onState || (() => {});
    this.onText = onText || (() => {});
    this.onError = onError || (() => {});
    this.state = 'idle';           // idle | recording | transcribing
    this.destroyed = false;
    this.stream = null;
    this.rec = null;
    this._cancelled = false;
  }

  setState(s) {
    if (this.destroyed) return;
    this.state = s;
    this.onState(s);
  }

  async start() {
    if (this.destroyed || this.state !== 'idle') return;
    this._cancelled = false;
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(
        { audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch (e) {
      if (!this.destroyed) this.onError(e);
      return;
    }
    // The button was tapped again (or the composer torn down) while the
    // permission prompt was still open: nothing saw this stream yet, so it
    // must be stopped here (the same trap voice-chat.js guards against, and
    // voice-chat.test.mjs covers for that overlay).
    if (this.destroyed || this._cancelled) { stream.getTracks().forEach(t => t.stop()); return; }
    this.stream = stream;
    this.mime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']
      .find(m => window.MediaRecorder && MediaRecorder.isTypeSupported(m)) || '';
    const chunks = [];
    const rec = new MediaRecorder(stream, this.mime ? { mimeType: this.mime } : {});
    this.rec = rec;
    rec.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
    rec.onstop = () => {
      this.stream?.getTracks().forEach(t => t.stop());
      this.stream = null;
      const cancelled = this.destroyed || this._cancelled;
      this._cancelled = false;
      if (cancelled) { this.setState('idle'); return; }
      this.transcribe(new Blob(chunks, { type: this.mime || 'audio/webm' }));
    };
    rec.start();
    this.setState('recording');
  }

  /** Tap while recording (or while the permission prompt is still open): stop and transcribe. */
  stop() {
    if (this.rec && this.rec.state !== 'inactive') { this.rec.stop(); return; }
    this._cancelled = true;      // still awaiting getUserMedia: cancel once it resolves
  }

  async transcribe(blob) {
    this.setState('transcribing');
    try {
      const fd = new FormData();
      const ext = (this.mime || '').includes('mp4') ? 'm4a' : 'webm';
      fd.append('file', blob, `dictation.${ext}`);
      fd.append('model', 'whisper-1');
      const r = await fetch('/voice/v1/audio/transcriptions', { method: 'POST', body: fd });
      if (!r.ok) throw new Error(`STT HTTP ${r.status}`);
      const text = ((await r.json()).text || '').trim();
      if (!this.destroyed && text) this.onText(text);
    } catch (e) {
      if (!this.destroyed) this.onError(e);
    } finally {
      this.setState('idle');
    }
  }

  /** Tab torn down / re-entered — the dashboard has no tab-unmount hook, so
   * this is the best stop point available (same limitation as elsewhere in
   * this file's caller, js/tabs/chat.js). */
  destroy() {
    this.destroyed = true;
    this._cancelled = true;
    if (this.rec && this.rec.state !== 'inactive') { try { this.rec.stop(); } catch { /* already stopping */ } }
    this.stream?.getTracks().forEach(t => t.stop());
    this.stream = null;
  }
}
