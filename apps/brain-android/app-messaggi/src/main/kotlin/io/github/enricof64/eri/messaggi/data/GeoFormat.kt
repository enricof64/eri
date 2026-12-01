// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import java.util.Locale

/** Formats one coordinate for `geo_uri`/Maps-link construction — always [Locale.ROOT], never the
 * device's default locale. On an Italian-locale phone, `String.format("%.5f", ...)` (no explicit
 * locale) uses `,` as the decimal separator, which would silently turn a plain `geo:` url with a
 * dot decimal separator into a broken four-field one with commas instead — not in a way that
 * throws. 5 decimal places (~1.1 m) matches the precision of a real incoming WhatsApp location on
 * this homeserver (see [locationMessageContent]'s doc). */
fun formatGeoCoordinate(value: Double): String = String.format(Locale.ROOT, "%.5f", value)
