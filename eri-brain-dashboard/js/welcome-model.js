// SPDX-License-Identifier: MPL-2.0
/**
 * First-run welcome (#381): the pure part. What works now and what is not
 * connected yet, from the real health of the services and the person's
 * connected modules. No DOM, no fetch: tests/welcome.test.mjs runs it.
 *
 * Inputs, as the API sends them:
 *   health    GET /v1/health/services   {services: [{name, ok}]}, or null
 *   services  GET /v1/users/<u>/services {services: {<key>: {configured, missing, elsewhere}}}, or null
 *
 * A null input means «could not ask»: the matching rows say `unknown`, never
 * `ok`. Claiming that something works when we did not check is the mistake a
 * welcome page must not make.
 */

/** Core features (no provider needed) and the services each one needs. */
export const CORE = [
  { id: 'chat',   needs: ['brain-assist'] },
  { id: 'memory', needs: ['eri-brain-api', 'postgres'] },
  { id: 'search', needs: ['eri-rag-api', 'postgres'] },
];

/**
 * Features that need a provider, the connector that turns each on (the one
 * «Connect» opens) and every connector that is enough. Tasks and calendar
 * reuse the Nextcloud login (README «What you get»).
 */
export const PROVIDED = [
  { id: 'tasks',    connect: 'tasks',     any: ['tasks', 'nextcloud'] },
  { id: 'calendar', connect: 'caldav',    any: ['caldav', 'nextcloud'] },
  { id: 'files',    connect: 'nextcloud', any: ['nextcloud'] },
];

/** Is one connected module linked and complete? `elsewhere` = it runs from the server's environment. */
export function isLinked(st) {
  if (!st || typeof st !== 'object') return false;
  if (st.elsewhere) return true;
  return !!st.configured && !(Array.isArray(st.missing) && st.missing.length);
}

/** 'ok' | 'down' | 'unknown' for one core feature. */
export function coreState(feature, health) {
  const list = health && Array.isArray(health.services) ? health.services : null;
  if (!list) return 'unknown';
  const byName = new Map(list.map(s => [s.name, !!s.ok]));
  if (feature.needs.some(n => !byName.has(n))) return 'unknown';
  return feature.needs.every(n => byName.get(n)) ? 'ok' : 'down';
}

/**
 * The whole picture:
 *   {core: [{id, state}], provided: [{id, connect, state: 'linked'|'missing'|'unknown'}],
 *    allLinked: bool}
 */
export function welcomeState({ health = null, services = null } = {}) {
  const core = CORE.map(f => ({ id: f.id, state: coreState(f, health) }));
  const svc = services && typeof services.services === 'object' && services.services
    ? services.services : null;
  const provided = PROVIDED.map(f => ({
    id: f.id,
    connect: f.connect,
    state: !svc ? 'unknown' : f.any.some(k => isLinked(svc[k])) ? 'linked' : 'missing',
  }));
  return { core, provided, allLinked: provided.every(p => p.state === 'linked') };
}

/**
 * Should the welcome show? Only when the server answered and said «not
 * dismissed». An older eri-brain-api without the route (404) or a network error
 * means we could not remember a dismissal, and a welcome that comes back after
 * every «Got it» is worse than none.
 */
export function shouldShow(pref) {
  return !!pref && typeof pref === 'object' && pref.dismissed === false;
}
