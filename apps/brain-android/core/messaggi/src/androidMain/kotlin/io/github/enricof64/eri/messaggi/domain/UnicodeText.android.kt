// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.domain

import java.text.Normalizer

internal actual fun unicodeNfc(s: String): String = Normalizer.normalize(s, Normalizer.Form.NFC)

internal actual fun unicodeNfd(s: String): String = Normalizer.normalize(s, Normalizer.Form.NFD)
