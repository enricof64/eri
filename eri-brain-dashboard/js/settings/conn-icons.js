// SPDX-License-Identifier: MPL-2.0
/**
 * Connection kind → logo registry for Impostazioni → Collegamenti and Connettori.
 *
 * One map: `kind` (the connector key of the catalog, or the id of a special
 * connection such as `github` or `google`) → the vendored mark in
 * vendor/brand-icons/ (Simple Icons 16.41.0, CC0, see the README there) and the
 * brand colour. The mark is inlined as SVG path data (conn-icon-paths.js; no file
 * or network fetch) and drawn with `currentColor`, so it is tinted by CSS and
 * works on light and dark; the colour is only a hint, mixed with the ink colour
 * of the theme so that a near-black brand stays readable on the dark theme.
 *
 * A kind without an entry (or whose logo licence is not CC0) gets a monogram
 * tile. Nothing here draws or edits a logo. Logos are trademarks of their
 * owners, used only to identify the service.
 */

import { ICON_PATHS } from './conn-icon-paths.js';

/** @type {Record<string, {mark: string, color: string}>} */
export const CONN_ICONS = {
  github: { mark: 'github', color: '#181717' },
  github_connect: { mark: 'github', color: '#181717' },
  github_app: { mark: 'github', color: '#181717' },
  google: { mark: 'google', color: '#4285F4' },
  nextcloud: { mark: 'nextcloud', color: '#0082C9' },
  paperless: { mark: 'paperlessngx', color: '#17541F' },
  immich: { mark: 'immich', color: '#4250AF' },
  jellyfin: { mark: 'jellyfin', color: '#00A4DC' },
  home_assistant: { mark: 'homeassistant', color: '#18BCF2' },
  mealie: { mark: 'mealie', color: '#E58325' },
  radarr: { mark: 'radarr', color: '#FFCB3D' },
  sonarr: { mark: 'sonarr', color: '#2596BE' },
  audiobookshelf: { mark: 'audiobookshelf', color: '#82612C' },
  freshrss: { mark: 'freshrss', color: '#0062BE' },
  karakeep: { mark: 'karakeep', color: '#000000' },
  siyuan: { mark: 'siyuan', color: '#D23F31' },
  affine: { mark: 'affine', color: '#1E96EB' },
  monica: { mark: 'monica', color: '#2C2B29' },
};

/** The registry entry of a kind, or null (→ monogram). `forge:github` style ids resolve by their prefix. */
export function iconFor(kind) {
  const k = String(kind || '');
  return CONN_ICONS[k] || CONN_ICONS[k.split(':').pop()] || null;
}

/** Up to two letters for the fallback tile ("Radarr" → "Ra"; "Home Assistant" → "HA"). */
export function monogram(label) {
  const words = String(label || '?').replace(/\([^)]*\)/g, ' ').split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  if (!words.length) return '?';
  return words.length > 1 ? (words[0][0] + words[1][0]).toUpperCase()
    : words[0].charAt(0).toUpperCase() + words[0].slice(1, 2).toLowerCase();
}

/** Inline `<svg>` of a mark: `currentColor`, decorative (the service name is always written next to it). */
export const iconSvg = mark => `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" focusable="false"><path d="${ICON_PATHS[mark] || ''}"/></svg>`;
