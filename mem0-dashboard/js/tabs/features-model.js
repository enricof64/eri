/**
 * Impostazioni → Funzioni («From core to full»): la parte pura
 * (testata in tests/features.test.mjs). I dati sono quelli di
 * GET /assist/v1/app/features (SPEC §245).
 */

export const STATES = ['ready', 'partial', 'missing', 'unknown'];
const STATE_SET = new Set(STATES);

/** Un valore sconosciuto del server non rompe la pagina: conta come «unknown». */
export const stateOf = r => (STATE_SET.has(r?.state) ? r.state : 'unknown');

/** Pronte da una parte, da fare dall'altra (nell'ordine in cui il server le dà). */
export function partition(rows) {
  const ready = [];
  const todo = [];
  for (const r of rows || []) (stateOf(r) === 'ready' ? ready : todo).push(r);
  return { ready, todo };
}

/** Percentuale di funzioni pronte (0-100), per la barra. */
export function progress(summary) {
  const total = Number(summary?.total) || 0;
  if (!total) return 0;
  return Math.round((100 * (Number(summary.ready) || 0)) / total);
}

/** I profili compose che mancano a `rows` fra quelli di «full», senza doppioni. */
export function missingFullProfiles(rows, fullProfiles) {
  const full = new Set(fullProfiles || []);
  const out = [];
  for (const r of rows || []) {
    const a = r?.action;
    if (r?.full && stateOf(r) !== 'ready' && a?.kind === 'profile' && full.has(a.profile) && !out.includes(a.profile)) {
      out.push(a.profile);
    }
  }
  return out;
}

/** `COMPOSE_PROFILES=a,b` da aggiungere a quelli già accesi (l'installer li unisce, non li sovrascrive). */
export const profilesLine = profiles => `COMPOSE_PROFILES=${[...new Set(profiles || [])].join(',')}`;

/** Le righe `.env` che un'azione di profilo chiede in più, ordinate per nome. */
export function envLines(action) {
  const e = action?.env;
  if (Array.isArray(e)) return e.map(String);
  return Object.entries(e || {}).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => `${k}=${v}`);
}

/**
 * Dove porta il pulsante di un'azione: una pagina delle Impostazioni (link
 * `/?settings=…`) oppure niente (profili e variabili si mostrano, non si
 * aprono). Solo percorsi locali: il server non può mandare altrove.
 */
export function actionHref(action) {
  if (action?.kind !== 'settings') return '';
  const section = String(action.section || '').replace(/[^a-z0-9_-]/gi, '');
  if (!section) return '';
  const focus = String(action.focus || '');
  return `/?settings=${section}${focus ? `&focus=${encodeURIComponent(focus)}` : ''}`;
}
