// SPDX-License-Identifier: MPL-2.0
/**
 * The assistant's name, as decided by the server (brain-assist /v1/me →
 * `assistant_name`: ASSISTANT_NAME or Sistema → Istanza). Never written in the
 * source: before, the dock and the voice chat had the name hand-written.
 *
 * A single request per page; if the chat is unreachable the product
 * default stays.
 */
export const DEFAULT_ASSISTANT_NAME = 'ERI';

let pending = null;

/**
 * The single name cleaner of the web client (i18n.js re-exports it): the same
 * alphabet the server accepts (letters, marks, digits, space, hyphen,
 * apostrophes), so control, format and bidi characters never survive. Returns ''
 * when nothing usable is left; use cleanName() for "or the product default".
 */
export function cleanAssistantName(raw) {
  const s = String(raw ?? '').normalize('NFC').replace(/[^\p{L}\p{M}\p{N} '\u2019-]/gu, '').trim().slice(0, 40);
  return /\p{L}/u.test(s) ? s : '';
}

/** The cleaned name, or the product default. */
export function cleanName(raw) {
  return cleanAssistantName(raw) || DEFAULT_ASSISTANT_NAME;
}

/**
 * The name for display next to text in another direction: wrapped in
 * first-strong isolate / pop (U+2068 ... U+2069) so an Arabic or Hebrew name
 * cannot reorder the surrounding sentence, nor the other way round. Use for
 * rendering only: search, comparisons and prompts take the plain name.
 */
export function isolateName(name) {
  return `\u2068${name}\u2069`;
}

export function assistantName() {
  if (!pending) {
    pending = fetch('/assist/v1/me', { headers: { Accept: 'application/json' } })
      .then(r => (r.ok ? r.json() : {}))
      .then(d => cleanName(d?.assistant_name))
      .catch(() => DEFAULT_ASSISTANT_NAME);
  }
  return pending;
}

/** Forget the cached name (after the person renamed their assistant). */
export function resetAssistantName() { pending = null; }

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
