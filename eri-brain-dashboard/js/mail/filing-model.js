// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail, «file this attachment into ERI Files» (SPEC §941.3.8) and «attachment text in the search index» (§941.3.7): the pure
 * model behind the reading-pane panel and the settings section. No browser global, no network. Everything a server answer
 * carries (folder names, file names, a model's reason) is DATA: the builders in `filing-ui.js` pass it through `escHtml` only.
 */

const REASONS = new Set(['rule', 'name_match', 'content']);
const SENSITIVE = new Set(['health', 'legal', 'finance']);
const ATT_STATES = new Set(['off', 'unavailable', 'indexing', 'waiting', 'ready']);
const ATT_REASONS = new Set(['too_large', 'unsupported_type', 'ocr_off', 'no_text', 'empty', 'malware', 'fetch_failed', 'gate_unavailable', 'gate_not_configured', 'operator_off']);

/** high / medium / low, for a word next to the number (the colour never carries it alone). */
export function confLevel(c) {
  const n = Number(c);
  return n >= 0.75 ? 'high' : n >= 0.45 ? 'medium' : 'low';
}

export function pathLabel(s) {
  return [s.space, ...(s.path || [])].filter(Boolean).join(' / ');
}

/** The server's answer for one attachment, reduced to the fields the panel draws (a missing field never throws). */
export function normProposal(p) {
  const sug = Array.isArray(p && p.suggestions) ? p.suggestions : [];
  return {
    id: String((p && p.id) || ''), state: ['proposed', 'saved', 'dismissed', 'undone'].includes(p && p.state) ? p.state : 'proposed',
    nonce: String((p && p.nonce) || ''),
    attachment: { id: String((p && p.attachment && p.attachment.id) || ''), name: String((p && p.attachment && p.attachment.name) || ''), size: Number((p && p.attachment && p.attachment.size) || 0) },
    suggestions: sug.map(s => ({ uid: String(s.uid || ''), space: String(s.space || ''), path: Array.isArray(s.path) ? s.path.map(String) : [], confidence: Math.max(0, Math.min(1, Number(s.confidence) || 0)), reason: String(s.reason || '') })).filter(s => s.uid).slice(0, 3),
    sensitive: SENSITIVE.has(p && p.sensitive) ? p.sensitive : 'none',
    classifier: p && p.classifier === 'unavailable' ? 'unavailable' : 'ok',
    saved: p && p.saved ? { space: String(p.saved.space || ''), name: String(p.saved.name || ''), folder: String(p.saved.folder || '') } : null,
  };
}

/** A reason is a known code (translated) or the model's own short phrase (shown as text). */
export function reasonKind(r) {
  return REASONS.has(r) ? r : 'text';
}

/** What a tap on a button of the panel may do now, by the proposal's state. Pure: the controller calls the server. */
export function actionsFor(p) {
  if (p.state === 'saved') return ['undo'];
  if (p.state === 'dismissed' || p.state === 'undone') return ['again'];
  return p.suggestions.length ? ['approve', 'other', 'dismiss'] : ['other', 'dismiss'];
}

/** The folders of the tree as a flat, sorted list for the «another folder» picker (a sensitive document: only the person's own space). */
export function pickerFolders(tree, sensitive) {
  const own = f => !SENSITIVE.has(sensitive) || f.own || (f.hint && f.hint.sensitive_ok);
  return (tree || []).filter(f => own(f) && !(f.hint && f.hint.off))
    .map(f => ({ uid: String(f.id), label: [f.space, ...(f.path || [])].join(' / ') }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** The settings line of one mailbox's attachment-text index: the state, whether the switch can move, and the codes with counts. */
export function attFacts(s) {
  const state = ATT_STATES.has(s && s.state) ? s.state : 'off';
  const reasons = Object.entries((s && s.reasons) || {}).map(([code, n]) => ({ code: ATT_REASONS.has(code) ? code : 'other', n: Number(n) || 0 }));
  return {
    state, enabled: !!(s && s.enabled), operator: !!(s && s.operator), gate: !!(s && s.gate), reason: ATT_REASONS.has(s && s.reason) ? s.reason : '',
    indexed: Number((s && s.indexed) || 0), pending: Number((s && s.pending) || 0), skipped: Number((s && s.skipped) || 0), failed: Number((s && s.failed) || 0),
    reasons, canSwitch: !!(s && s.operator), canRun: !!(s && s.enabled && s.gate && s.operator && Number(s.pending) > 0), canRetry: !!(s && s.enabled && Number(s.failed) > 0),
  };
}
