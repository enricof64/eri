// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FileItem
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Compact rows: the name shortening and the thumbnail rules (invented names only). */
class FilesManagerTest {
    private fun file(name: String, size: Long = 1000) = FileItem(id = "i-$name", name = name, size = size)

    @Test fun shortNamesAreUntouched() {
        assertEquals("report.pdf", FilesFormat.shortName("report.pdf"))
    }

    @Test fun longNameKeepsStartEndAndExtension() {
        val name = "ACME_PLAN_3000_2026_12_contract_final_signed_by_both_parties_v7.pdf"
        val s = FilesFormat.shortName(name, 40)
        assertTrue(s.length <= 40, s)
        assertTrue(s.startsWith("ACME_PLAN"), s)
        assertTrue(s.endsWith("parties_v7.pdf") || s.endsWith("_v7.pdf"), s)
        assertTrue('…' in s)
    }

    @Test fun twoNamesDifferingAtTheEndStayDistinct() {
        val a = FilesFormat.shortName("ACME_PLAN_3000_statement_of_account_for_the_year_2025_part_1.pdf", 40)
        val b = FilesFormat.shortName("ACME_PLAN_3000_statement_of_account_for_the_year_2025_part_2.pdf", 40)
        assertTrue(a != b)
    }

    @Test fun serverThumbnailsOnlyForPicturesItDecodes() {
        assertTrue(FilesThumbs.serverHasThumb(file("a.JPG")))
        assertTrue(FilesThumbs.serverHasThumb(file("a.webp")))
        assertFalse(FilesThumbs.serverHasThumb(file("a.heic")))
        assertFalse(FilesThumbs.serverHasThumb(file("a.pdf")))
        assertFalse(FilesThumbs.serverHasThumb(file("a.png", size = 0)))
        assertFalse(FilesThumbs.serverHasThumb(FileItem(id = "d", name = "photos.png", isDir = true)))
    }

    @Test fun pdfThumbnailOnlyForSmallPdfs() {
        assertTrue(FilesThumbs.pdfThumbWanted(file("a.pdf", 100_000)))
        assertFalse(FilesThumbs.pdfThumbWanted(file("a.pdf", FilesThumbs.PDF_MAX_BYTES + 1)))
        assertFalse(FilesThumbs.pdfThumbWanted(file("a.txt")))
    }

    @Test fun glyphByKind() {
        assertEquals(FilesThumbs.Glyph.PDF, FilesThumbs.glyph(file("a.pdf")))
        assertEquals(FilesThumbs.Glyph.VIDEO, FilesThumbs.glyph(file("a.mp4")))
        assertEquals(FilesThumbs.Glyph.SHEET, FilesThumbs.glyph(file("a.xlsx")))
        assertEquals(FilesThumbs.Glyph.DOCUMENT, FilesThumbs.glyph(file("a.docx")))
        assertEquals(FilesThumbs.Glyph.FOLDER, FilesThumbs.glyph(FileItem(id = "d", name = "x", isDir = true)))
        assertEquals(FilesThumbs.Glyph.FILE, FilesThumbs.glyph(file("a.bin")))
    }
}
