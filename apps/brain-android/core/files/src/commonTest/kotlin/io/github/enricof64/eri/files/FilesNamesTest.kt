// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class FilesNamesTest {
    @Test fun validNames() {
        assertTrue(FilesNames.isValid("declaration.pdf"))
        assertTrue(FilesNames.isValid("Café menu.txt"))
        assertTrue(FilesNames.isValid("a".repeat(255)))
        assertTrue(FilesNames.isValid(".hidden-but-allowed"))
    }

    @Test fun invalidNames() {
        assertEquals(FilesNames.Problem.EMPTY, FilesNames.problem(""))
        assertEquals(FilesNames.Problem.DOT, FilesNames.problem("."))
        assertEquals(FilesNames.Problem.DOT, FilesNames.problem(".."))
        assertEquals(FilesNames.Problem.SEPARATOR, FilesNames.problem("a/b"))
        assertEquals(FilesNames.Problem.NUL, FilesNames.problem("a\u0000b"))
        assertEquals(FilesNames.Problem.TOO_LONG, FilesNames.problem("a".repeat(256)))
    }

    /** The limit is 255 UTF-8 BYTES, not characters: 128 two-byte characters are 256 bytes. */
    @Test fun lengthIsCountedInBytes() {
        assertEquals(FilesNames.Problem.TOO_LONG, FilesNames.problem("é".repeat(128)))
        assertNull(FilesNames.problem("é".repeat(127)))
        assertEquals(FilesNames.Problem.TOO_LONG, FilesNames.problem("📄".repeat(64))) // 4 bytes each = 256
    }

    @Test fun hiddenNamesAreRefused() {
        assertEquals(FilesNames.Problem.HIDDEN, FilesNames.problem(".eri-root"))
        assertEquals(FilesNames.Problem.HIDDEN, FilesNames.problem("upload.bin.eri-part"))
        assertTrue(FilesNames.isHidden("x.eri-part"))
        assertFalse(FilesNames.isHidden("x.eri-parts"))
    }

    @Test fun caseCollisionsAreCaughtWithoutNormaliser() {
        assertTrue(FilesNames.collide("A.txt", "a.txt", NoNormalizer))
        assertEquals(listOf("report.PDF"), FilesNames.collisions("Report.pdf", listOf("report.PDF", "other.pdf"), NoNormalizer))
    }

    @Test fun pathProblemsNameTheFirstBadComponent() {
        assertNull(FilePath.problem("Taxes/2026/declaration.pdf"))
        assertEquals(FilesNames.Problem.EMPTY, FilePath.problem(""))
        assertEquals(FilesNames.Problem.EMPTY, FilePath.problem("///"))
        assertEquals(FilesNames.Problem.DOT, FilePath.problem("a/../b"))
        assertEquals(FilesNames.Problem.HIDDEN, FilePath.problem("a/.eri-root"))
    }

    @Test fun pathHelpers() {
        assertEquals("a/b", FilePath.child("a", "b"))
        assertEquals("b", FilePath.child("", "b"))
        assertEquals("a", FilePath.parent("a/b"))
        assertEquals("", FilePath.parent("a"))
        assertEquals("b", FilePath.name("a/b"))
        assertTrue(FilePath.isInside("a/b/c", "a/b"))
        assertTrue(FilePath.isInside("a/b", "a/b"))
        assertFalse(FilePath.isInside("a/bc", "a/b"), "a sibling with the same prefix is not inside")
    }
}
