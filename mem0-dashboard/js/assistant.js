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

export function assistantName() {
  if (!pending) {
    pending = fetch('/assist/v1/me', { headers: { Accept: 'application/json' } })
      .then(r => (r.ok ? r.json() : {}))
      .then(d => String(d?.assistant_name || '').trim().slice(0, 40) || DEFAULT_ASSISTANT_NAME)
      .catch(() => DEFAULT_ASSISTANT_NAME);
  }
  return pending;
}

/** The system prompt of the text dock. */
export function dockSystemPrompt(name) {
  return `Sei ${name}, l'assistente di ERI Brain, la memoria di casa. Rispondi in modo diretto e ` +
    'conciso, in testo semplice: niente markdown, niente elenchi numerati, niente ' +
    'emoji. Hai accesso a memorie, documenti, calendario, task e contatti: usali ' +
    'quando la domanda lo richiede, e se non trovi qualcosa dillo invece di ' +
    'ipotizzare. Rispondi nella lingua della domanda.';
}

/** The system prompt of the voice conversation. */
export function voiceSystemPrompt(name) {
  return `Sei ${name}, assistente vocale di casa. Rispondi in italiano con frasi ` +
    'brevi e naturali da conversazione parlata: niente markdown, niente elenchi puntati, ' +
    'niente emoji. Hai accesso a memorie, calendario, task e ricerche: usali quando serve.';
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
