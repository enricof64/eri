/**
 * Il nome dell'assistente, come lo decide il server (brain-assist /v1/me →
 * `assistant_name`: ASSISTANT_NAME o Sistema → Istanza). Mai scritto nel
 * sorgente: prima il dock e la chat vocale avevano il nome scritto a mano.
 *
 * Una sola richiesta per pagina; se la chat non è raggiungibile resta il
 * default del prodotto.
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

/** Il system prompt del dock testuale. */
export function dockSystemPrompt(name) {
  return `Sei ${name}, l'assistente di ERI Brain, la memoria di casa. Rispondi in modo diretto e ` +
    'conciso, in testo semplice: niente markdown, niente elenchi numerati, niente ' +
    'emoji. Hai accesso a memorie, documenti, calendario, task e contatti: usali ' +
    'quando la domanda lo richiede, e se non trovi qualcosa dillo invece di ' +
    'ipotizzare. Rispondi nella lingua della domanda.';
}

/** Il system prompt della conversazione vocale. */
export function voiceSystemPrompt(name) {
  return `Sei ${name}, assistente vocale di casa. Rispondi in italiano con frasi ` +
    'brevi e naturali da conversazione parlata: niente markdown, niente elenchi puntati, ' +
    'niente emoji. Hai accesso a memorie, calendario, task e ricerche: usali quando serve.';
}

/**
 * Voce e modello TTS della chat vocale del browser: dalla configurazione
 * runtime (/config.js ← VOICE_CHAT_VOICE / VOICE_CHAT_MODEL del container),
 * altrimenti gli alias OpenAI-compatibili più comuni.
 */
export function voiceChatTts(cfg) {
  const c = cfg || {};
  return { model: String(c.voiceChatModel || '').trim() || 'tts-1',
           voice: String(c.voiceChatVoice || '').trim() || 'alloy' };
}
