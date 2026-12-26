// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class IosNamesTest {
    private val n = IosNameNormalizer
    private val composed = "Café.txt"
    private val decomposed = "Café.txt"

    @Test fun nfdBecomesNfc() {
        assertEquals(composed, n.nfc(decomposed))
        assertEquals(composed, n.nfc(composed))
        assertEquals("plain.txt", n.nfc("plain.txt"))
    }

    @Test fun composedAndDecomposedCollideAndCaseIsIgnored() {
        assertTrue(FilesNames.collide(composed, decomposed, n))
        assertTrue(FilesNames.collide("Foto.JPG", "foto.jpg", n))
        assertTrue(FilesNames.collide("CAFÉ.TXT", decomposed, n))
        assertFalse(FilesNames.collide("cafe.txt", composed, n), "an accent is a different letter")
        // without the platform normaliser the two spellings would NOT be seen as equal: this is what the iOS one is for
        assertFalse(FilesNames.collide(composed, decomposed, NoNormalizer))
    }

    @Test fun uniqueNameAvoidsBothKinds() {
        val taken = listOf("foto.jpg", "Café.txt")
        val f = FilesNames.uniqueName("Foto.JPG", taken, n)
        assertFalse(taken.any { FilesNames.collide(it, f, n) }, "the suggested name collides with nothing in the folder: $f")
        val u = FilesNames.uniqueName(composed, taken, n)
        assertFalse(taken.any { FilesNames.collide(it, u, n) }, "the suggested name collides with nothing in the folder: $u")
    }

    @Test fun lowerIsNotLocaleDependent() {
        assertEquals("i", n.lower("I"))
        assertEquals("straße", n.lower("STRAßE"))
    }
}
