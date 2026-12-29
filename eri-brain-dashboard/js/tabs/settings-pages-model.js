// SPDX-License-Identifier: MPL-2.0
/**
 * Settings v2: 6 «Me» pages and 4 «Admin» pages made of condensed cards (design doc §3).
 * Pure, no DOM: tests/settings-pages.test.mjs pins it.
 *
 * Every card wraps ONE legacy section renderer of tabs/sistema.js (`legacy`), so nothing is rewritten or removed:
 * the old section is the card's expanded body. Old ids (and the ids the apps keep emitting) land on page + card
 * through js/settings-routes.js.
 */
import { resolveSettingsLink } from '../settings-routes.js';
import { needsOk } from '../capabilities-model.js';

/** `intro` cards open the first-run flow instead of a legacy renderer. `also` = other old ids that land on the same card. */
export const PAGES = [
  { id: 'me-profile', area: 'me', cards: [
    { id: 'appearance', legacy: 'aspetto' },
    { id: 'introduction', kind: 'intro', also: ['interview', 'importai', 'importchats'] },
    { id: 'audit', legacy: 'gestisci', memberOnly: true },
  ] },
  { id: 'me-connections', area: 'me', cards: [
    { id: 'status', legacy: 'funzioni', needs: ['assist'] },
    { id: 'connections', legacy: 'collegamenti' },
    { id: 'setup', legacy: 'setup', needs: ['assist'] },     // SPEC §838: the Settings chat
  ] },
  { id: 'me-chat', area: 'me', cards: [
    { id: 'prefs', legacy: 'chat', needs: ['assist'] },
    { id: 'keys', legacy: 'mymodels', needs: ['assist'] },
    { id: 'usage', legacy: 'usage', needs: ['assist'] },       // SPEC §1007
    { id: 'safety', legacy: 'sicurezza', needs: ['assist'] },
  ] },
  { id: 'me-notifications', area: 'me', cards: [
    { id: 'proactive', legacy: 'proattivo', needs: ['assist'] },
  ] },
  { id: 'me-devices', area: 'me', cards: [
    { id: 'app', legacy: 'app' },
    { id: 'appset', legacy: 'telefono' },
  ] },
  { id: 'me-memory', area: 'me', cards: [
    { id: 'access', legacy: 'memaccess' },
    { id: 'spaces', legacy: 'spazi', spaces: true },
  ] },
  { id: 'admin-overview', area: 'admin', cards: [
    { id: 'health', legacy: 'panoramica' },
    { id: 'updates', legacy: 'aggiornamenti' },
  ] },
  { id: 'admin-services', area: 'admin', cards: [
    { id: 'services', legacy: 'servizi' },
    { id: 'automations', legacy: 'automazioni', needs: ['assist'] },
    { id: 'transformations', legacy: 'trasformazioni' },
    { id: 'modules', legacy: 'moduli' },
  ] },
  { id: 'admin-models', area: 'admin', cards: [
    { id: 'roles', legacy: 'modelli', needs: ['assist'] },
    { id: 'instance', legacy: 'istanza', needs: ['assist'] },
  ] },
  { id: 'admin-people', area: 'admin', cards: [
    { id: 'people', legacy: 'utenti' },
    { id: 'actas', legacy: 'gestisci' },
    { id: 'visibility', legacy: 'visibilita' },
    { id: 'grants', legacy: 'accessi' },
    { id: 'onboarding', kind: 'onboarding-reset' },
  ] },
];

export const pageOf = id => PAGES.find(p => p.id === id) || null;

/**
 * The pages and cards this person sees. A member never gets Admin; `audit` is the member's view of «who touched my profile».
 * `modules` (GET /v1/capabilities, null = unknown): a card with `needs: ['assist']` is hidden when that module is off.
 */
export function visiblePages(me, spacesOn, modules = null) {
  const admin = !!(me && me.is_admin);
  return PAGES.filter(p => p.area === 'me' || admin).map(p => ({
    ...p,
    cards: p.cards.filter(c => (!c.spaces || spacesOn) && (!c.memberOnly || !admin) && needsOk(c, modules)),
  })).filter(p => p.cards.length);
}

/** Every legacy section id a card answers for. */
export const legacyIds = c => [...(c.legacy ? [c.legacy] : []), ...(c.also || [])];

/**
 * Where an old or canonical id lands. Always returns a page the person can see, plus the card to expand and a notice
 * (`unknown` | `admin_only`) when the link was rerouted: never silent.
 * @returns {{page: string, card: string|null, notice?: string, step?: string}}
 */
export function locate(section, focus, me, spacesOn, modules = null) {
  const r = resolveSettingsLink({ section, focus, isAdmin: !!(me && me.is_admin) });
  const pages = visiblePages(me, spacesOn, modules);
  let page = pages.find(p => p.id === r.page) || pages[0];
  const out = { page: page.id, card: null };
  if (r.notice) out.notice = r.notice;
  const byCard = page.cards.find(c => c.id === r.card);
  const byLegacy = page.cards.find(c => legacyIds(c).includes(section) || legacyIds(c).includes(r.legacy));
  const card = byCard || byLegacy || null;
  // a restricted target for a member shows the page, not a card of something else
  if (card && !(r.notice && !byCard && !byLegacy)) out.card = card.id;
  if (card && card.kind === 'intro') out.step = section === 'interview' || section === 'introduction' ? 'intro' : section === 'importai' || section === 'importchats' ? 'memories' : undefined;
  return out;
}

/**
 * One-line state of a card, or null when the card only shows its short description.
 * @returns {{key: string, params?: object, tone: 'ok'|'warn'|''} | null}
 */
export function cardSummary(cardId, ctx = {}) {
  if (cardId === 'introduction') {
    const st = ctx.onboarding && ctx.onboarding.flow && ctx.onboarding.flow.status;
    if (st === 'done') return { key: 'settings2.sum.intro_done', tone: 'ok' };
    if (st === 'dismissed') return { key: 'settings2.sum.intro_skipped', tone: '' };
    return ctx.onboarding ? { key: 'settings2.sum.intro_todo', tone: 'warn' } : null;
  }
  if (cardId === 'connections' && ctx.linked != null) {
    const n = ctx.linked;
    return n > 0 ? { key: 'settings2.sum.connected', params: { count: n }, tone: 'ok' } : { key: 'settings2.sum.none_connected', tone: 'warn' };
  }
  if (cardId === 'appearance' && ctx.theme) return { key: 'settings2.sum.theme', params: { theme: ctx.theme }, tone: '' };
  return null;
}

/** Lower-case, accent-free form of a text: «Posta», «posta» and «pósta» are the same word for the search box. */
export const fold = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

/**
 * Does the search box text match any of the card's texts (titles come already translated; the last one is usually the
 * card's `keywords`: what really lives inside it, e.g. «Gmail» inside Connections)? Every word of the query must appear
 * somewhere, so «google mail» finds the card that has both; accents and case are ignored.
 */
export function matches(query, ...texts) {
  const words = fold(query).split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = texts.map(fold).join(' \n ');
  return words.every(w => hay.includes(w));
}

/** Feature flag: the new layout is the default; `localStorage sb-set-v2 = 0` brings back the classic one (and `1` the new). */
export const V2_KEY = 'sb-set-v2';
export function v2Enabled(read) {
  try { const v = read(V2_KEY); return v === null || v === undefined ? V2_DEFAULT : v === '1'; } catch { return V2_DEFAULT; }
}
export const V2_DEFAULT = true;
