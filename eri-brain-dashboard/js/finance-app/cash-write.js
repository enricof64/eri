// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the person's own edits of the cash-flow layer from their own screen (docs/dev/eri-finance-cashflow.md 18).
 * Every edit is the contract's two steps: `plan/prepare` validates it and freezes a revision (nothing is written), `plan/write` applies it with that
 * revision (the service answers 409 when the data moved in between). The result is a code, never a server sentence: the screen words it.
 *
 * Nothing here moves money: the operations change how the person's own numbers read their accounts.
 */

/** The operations this layer may call (the proxy knows the same list; an unknown name is refused before any request). */
export const CASH_OPS = ['role_set', 'role_clear', 'income_confirm', 'income_clear', 'pair_confirm', 'pair_clear', 'occurrence_set', 'recurring_set', 'reserve_set',
  'earmark_set', 'goal_contribution_set', 'debt_terms_set', 'allocation_set', 'allocation_reduce', 'activity_create', 'activity_category_set', 'activity_rule_set', 'activity_rule_clear', 'activity_tax_set'];

/** What went wrong, as a stable word: `cards` (the person asked for a phone approval for every change), `stale` (the data moved), `invalid`, `off`, `error`. */
export function writeFailure(e) {
  const code = String((e && e.code) || '');
  const status = Number(e && e.status) || 0;
  if (status === 403) return 'cards';
  if (status === 409) return 'stale';
  if (status === 422 || code === 'finance.invalid') return 'invalid';
  if (status === 404 || code === 'finance.view_disabled' || code === 'finance.not_found') return 'off';
  return 'error';
}

/** `{ ok: true }` or `{ ok: false, failure }`. `client` is the page's finance client (`post`). */
export async function planWrite(client, operation, args) {
  if (!CASH_OPS.includes(operation)) return { ok: false, failure: 'invalid' };
  try {
    const prep = await client.post('plan/prepare', { operation, args });
    await client.post('plan/write', { operation, args: { ...args, rev: prep && prep.rev } });
    return { ok: true };
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    return { ok: false, failure: writeFailure(e) };
  }
}

/** The person's own switches (`plan/setting`: trend alerts on/off, quiet hours, cash-flow switch). Same result shape as `planWrite`. */
export async function settingWrite(client, patch) {
  try {
    await client.put('plan/setting', patch);
    return { ok: true };
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    return { ok: false, failure: writeFailure(e) };
  }
}
