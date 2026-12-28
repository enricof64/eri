// SPDX-License-Identifier: MPL-2.0
/**
 * Pure helpers of the second-factor blocks in Settings: the person's status line (GET /v1/auth/2fa) and the
 * administrator's policy form (GET/PUT /v1/admin/auth/2fa-policy). No DOM, no network. The enrolment itself is
 * the page /second-factor.html (js/second-factor.js): this module never touches a secret, a code or a QR.
 */

export const MODES = ['off', 'admins', 'all'];
export const MAX_GRACE = 90;
/** Codes the policy route answers on purpose (eri-brain-api second_factor.py) → the key of their sentence. */
export const POLICY_ERRORS = {
  '2fa.no_key': 'secondfactor.err_nokey',
  '2fa.admin_must_satisfy': 'tab.sistema.twofa.err_must_satisfy',
  '2fa.code_required': 'tab.sistema.twofa.err_code_required',
};

/** What to say about the person's own second factor. Returns {key, params, tone: 'ok'|'warn'|''}. */
export function describeStatus(s) {
  const d = s && typeof s === 'object' ? s : {};
  if (d.enrolled) return { key: 'tab.sistema.twofa.on', params: { left: Number(d.recovery_left) || 0 }, tone: 'ok' };
  if (d.pending) return { key: 'tab.sistema.twofa.pending', params: {}, tone: 'warn' };
  if (d.idp_strong) return { key: 'tab.sistema.twofa.idp', params: {}, tone: 'ok' };
  if (d.required) return { key: d.in_grace ? 'tab.sistema.twofa.required_grace' : 'tab.sistema.twofa.required', params: {}, tone: 'warn' };
  return { key: 'tab.sistema.twofa.off', params: {}, tone: '' };
}

/** The label of the main button: set up, finish, or manage. */
export function actionKey(s) {
  if (s && s.enrolled) return 'tab.sistema.twofa.manage';
  if (s && s.pending) return 'tab.sistema.twofa.finish';
  return 'tab.sistema.twofa.setup';
}

export function normalizePolicy(p) {
  const d = p && typeof p === 'object' ? p : {};
  const grace = Number.isInteger(d.grace_days) && d.grace_days >= 0 && d.grace_days <= MAX_GRACE ? d.grace_days : 7;
  return { mode: MODES.includes(d.mode) ? d.mode : 'off', grace, pinned: !!d.pinned_by_env };
}

/** The PUT body from the form, or null when the grace field is not a whole number of days 0..90. trusted_amr is left to the server. */
export function policyBody(mode, graceText) {
  if (!MODES.includes(mode)) return null;
  const s = String(graceText ?? '').trim();
  if (!/^\d{1,2}$/.test(s) || Number(s) > MAX_GRACE) return null;
  return { mode, grace_days: Number(s) };
}

/** The sentence key for a refusal: ours by code, or '' (the caller shows the plain message). */
export function policyErrorKey(code) {
  return Object.hasOwn(POLICY_ERRORS, code) ? POLICY_ERRORS[code] : '';
}

/** Does this refusal mean «go and verify your own code first» (so the screen offers the link)? */
export const needsVerify = code => code === '2fa.admin_must_satisfy' || code === '2fa.code_required';
