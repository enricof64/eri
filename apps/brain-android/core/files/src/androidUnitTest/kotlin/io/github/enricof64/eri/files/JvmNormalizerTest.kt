// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import java.text.Normalizer
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The JVM [NameNormalizer] (what S1 will ship on Android) against the vectors of `names.rs`. */
class JvmNormalizerTest {
    private val jvm = object : NameNormalizer {
        override fun nfc(s: String): String = Normalizer.normalize(s, Normalizer.Form.NFC)
    }

    @Test fun composedAndDecomposedCollide() {
        assertTrue(FilesNames.collide("café.md", "café.md", jvm))
        assertFalse(FilesNames.collide("café.md", "café.md", NoNormalizer), "without a normaliser the spellings differ: the server decides")
    }

    @Test fun caseCollides() {
        assertTrue(FilesNames.collide("Report.PDF", "report.pdf", jvm))
        assertFalse(FilesNames.collide("a.pdf", "b.pdf", jvm))
    }

    /** `name_key` is NFC + lowercase, NOT a full case fold: `Straße` and `STRASSE` are DIFFERENT names on the server. */
    @Test fun sharpSDoesNotFoldToSs() {
        assertFalse(FilesNames.collide("Straße", "STRASSE", jvm))
        assertEquals("straße", FilesNames.nameKey("Straße", jvm))
    }

    @Test fun maybeDecomposedSeesCombiningMarks() {
        assertTrue(FilesNames.maybeDecomposed("café"))
        assertFalse(FilesNames.maybeDecomposed("café"))
    }
}
