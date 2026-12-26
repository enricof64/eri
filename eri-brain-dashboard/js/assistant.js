// SPDX-License-Identifier: MPL-2.0
/**
 * The assistant's name, as decided by the server (brain-assist /v1/me →
 * `assistant_name`: ASSISTANT_NAME or Sistema → Istanza). Never written in the
 * source: before, the dock and the voice chat had the name hand-written.
 *
 * A single request per page; if the chat is unreachable the product
 * default stays.
 */
import { DEFAULT_ASSISTANT_NAME, cleanAssistantName, isolateName, setAssistantName as setCatalogName } from './i18n.js';

export { DEFAULT_ASSISTANT_NAME, cleanAssistantName, isolateName };

let pending = null;
let shown = null;                 // the name the page last showed (null until the first answer)
let lastCheck = 0;
const listeners = new Set();

/** The cleaned name, or the product default. */
export function cleanName(raw) {
  return cleanAssistantName(raw) || DEFAULT_ASSISTANT_NAME;
}

/**
 * A name arrived (first read, a rename here, a rename seen on return): put it into the catalog strings and, when it is
 * not the one the page is showing, tell whoever drew it so they can redraw WITHOUT a reload.
 */
function publish(name) {
  setCatalogName(name);
  const changed = shown !== null && shown !== name;
  shown = name;
  if (changed) for (const cb of [...listeners]) { try { cb(name); } catch { /* a listener must not break the others */ } }
}

/** Call `cb(name)` whenever the assistant's name changes after the page has drawn it. Returns the unsubscribe. */
export function onAssistantName(cb) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

async function fetchName() {
  const r = await fetch('/assist/v1/me', { headers: { Accept: 'application/json' } });
  return cleanName(r.ok ? (await r.json())?.assistant_name : null);
}

export function assistantName() {
  if (!pending) {
    pending = fetchName()
      .then(name => { publish(name); return name; })
      .catch(() => DEFAULT_ASSISTANT_NAME);
  }
  return pending;
}

/**
 * Forget the cached name (after the person renamed their assistant). With `next` (the name the server just
 * confirmed) the new name is used at once: catalog strings and listeners, no reload.
 */
export function resetAssistantName(next) {
  pending = null;
  if (next !== undefined && next !== null) {
    const name = cleanName(next);
    pending = Promise.resolve(name);
    publish(name);
  }
}

/**
 * Re-read `/v1/me` (the name can be changed from another device or the admin pages while this tab sits in the
 * background). Throttled; a failure keeps the name on screen. Resolves to the name now in use.
 */
export async function refreshAssistantName({ force = false, now = Date.now() } = {}) {
  if (!force && now - lastCheck < 20000) return shown || DEFAULT_ASSISTANT_NAME;
  lastCheck = now;
  try {
    const name = await fetchName();
    pending = Promise.resolve(name);
    publish(name);
    return name;
  } catch { return shown || DEFAULT_ASSISTANT_NAME; }
}

/** Refresh the name when the tab becomes visible or the window regains focus (once per page). */
export function refreshOnReturn(doc = typeof document !== 'undefined' ? document : null, win = typeof window !== 'undefined' ? window : null) {
  if (!doc || !win || doc.__anReturn) return;
  doc.__anReturn = true;
  doc.addEventListener('visibilitychange', () => { if (doc.visibilityState === 'visible') refreshAssistantName(); });
  win.addEventListener('focus', () => { refreshAssistantName(); });
}

/** Test hook: forget everything the module knows. */
export function _resetForTests() { pending = null; shown = null; lastCheck = 0; listeners.clear(); }

// Model-facing text is English (rule of 2026-10-29). The language the model
// answers in is decided by the page's locale (`lang`, from i18n.js), never by
// the language the prompt is written in.
const LANG_NAMES = { it: 'Italian', en: 'English', fr: 'French', de: 'German', es: 'Spanish' };

/** The system prompt of the text dock. `lang`: the page's locale (it, en, ...). */
export function dockSystemPrompt(name, lang) {
  const first = LANG_NAMES[lang]
    ? `Reply in the language of the question; if it is unclear, use ${LANG_NAMES[lang]}.`
    : 'Reply in the language of the question.';
  return `You are ${name}, the assistant of ERI Brain, the home's memory. Answer directly and ` +
    'concisely, in plain text: no markdown, no numbered lists, no emoji. You have access to ' +
    'memories, documents, calendar, tasks and contacts: use them when the question calls for it, ' +
    `and if you cannot find something, say so instead of guessing. ${first}`;
}

/** The system prompt of the voice conversation. `lang`: the page's locale. */
export function voiceSystemPrompt(name, lang) {
  const speak = LANG_NAMES[lang] ? `Reply in ${LANG_NAMES[lang]}` : "Reply in the user's language";
  return `You are ${name}, the home's voice assistant. ${speak}, with short, natural sentences ` +
    'as in spoken conversation: no markdown, no bullet lists, no emoji. You have access to ' +
    'memories, calendar, tasks and searches: use them when needed.';
}

/**
 * Voice and TTS model of the browser's voice chat: from the runtime
 * configuration (/config.js ← VOICE_CHAT_VOICE / VOICE_CHAT_MODEL of the container),
 * otherwise the most common OpenAI-compatible aliases.
 */
export function voiceChatTts(cfg) {
  const c = cfg || {};
  return { model: String(c.voiceChatModel || '').trim() || 'tts-1',
           voice: String(c.voiceChatVoice || '').trim() || 'alloy' };
}
