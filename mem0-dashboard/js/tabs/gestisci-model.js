// SPDX-License-Identifier: AGPL-3.0-only
// «Gestisci utenti»: what the panel shows by default and who can be entered.
// Pure (no DOM, no fetch) so the rules are pinned by node tests.
//
// The rule (2026-11-18): the panel NEVER preselects or loads another person.
// It opens on the signed-in person; another person's configuration is read
// only after an explicit «Configure as <person>» (the server records that).

/** The person whose configuration the panel shows when it opens: always self. */
export const defaultTarget = me => (me && me.user_id) || '';

/**
 * The people an administrator may enter as: active humans other than self.
 * Never an agent or a shared scope (they are not people). `users` comes from
 * the registry list; the filter is repeated here because the server list also
 * carries them.
 */
export function enterableUsers(users, me) {
  const self = defaultTarget(me);
  return (users || []).filter(u => u && u.kind === 'human' && u.active !== false && u.user_id !== self);
}

/**
 * Shared scopes (the household): not people, nobody to enter as. They keep their
 * own entry, opened directly as shared configuration.
 */
export const sharedSpaces = users => (users || []).filter(u => u && u.kind === 'shared' && u.active !== false);

/** Does entering this person need an explicit confirmation (another admin)? */
export const needsConfirm = u => !!(u && u.is_admin);
