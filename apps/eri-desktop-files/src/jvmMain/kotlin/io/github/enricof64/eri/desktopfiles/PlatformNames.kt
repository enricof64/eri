// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import java.text.Normalizer

/**
 * NFC as the server does it (`lowercase(NFC(name))`). APFS keeps the bytes of a name and is case-insensitive by default, so
 * "Café.txt" typed here, read from a picked file and "CAFÉ.TXT" are one name for the server. [lower] stays Kotlin's
 * locale-independent `lowercase()` (never the Mac's locale: a Turkish Mac must not turn "I" into a dotless "ı").
 */
object MacNameNormalizer : NameNormalizer {
    override fun nfc(s: String): String = Normalizer.normalize(s, Normalizer.Form.NFC)
}
