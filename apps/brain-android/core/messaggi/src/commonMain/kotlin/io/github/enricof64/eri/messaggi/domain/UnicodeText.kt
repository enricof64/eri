// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/**
 * Unicode normalisation, the one thing the pure domain code needs from the platform (`java.text.Normalizer` on
 * Android, `NSString` on iOS). NFC composes (`e` + combining acute becomes `é`), NFD decomposes (`é` becomes
 * `e` + combining acute).
 */
internal expect fun unicodeNfc(s: String): String

internal expect fun unicodeNfd(s: String): String
