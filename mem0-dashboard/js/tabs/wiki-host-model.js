// SPDX-License-Identifier: AGPL-3.0-only
/** Pure helpers of the Wiki page (tabs/wiki.js): which view opens first, which addresses belong to which. */

/** `#wiki/<id>` is the legacy SiYuan address; `#wp/<page>` is the native wiki's. */
export const isLegacyHash = hash => /^#wiki(\/|$)/.test(String(hash || ''));
export const isNativeHash = hash => /^#wp(\/|$)/.test(String(hash || ''));

/** Section that opens: 'native' | 'siyuan'. A SiYuan address opens SiYuan only when it exists. */
export function pickMode({ native, siyuan, hash }) {
  if (!native) return 'siyuan';
  if (siyuan && isLegacyHash(hash) && !isNativeHash(hash)) return 'siyuan';
  return 'native';
}

/** Any address that belongs to the Wiki section, whichever view it targets. */
export const isWikiSectionHash = hash => isLegacyHash(hash) || isNativeHash(hash);
