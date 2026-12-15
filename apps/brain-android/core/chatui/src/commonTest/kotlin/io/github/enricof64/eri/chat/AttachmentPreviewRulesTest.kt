// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.ui.AttachmentImageLoader
import io.github.enricof64.eri.chat.ui.AttachmentPreviewRules as R
import io.github.enricof64.eri.chat.ui.FileFamily
import io.github.enricof64.eri.chat.ui.PreviewKind
import io.github.enricof64.eri.shared.history.HistoryAttachment
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §666: which attachments get a picture, a file card or a chip; the grid and the caps. Synthetic data only. */
class AttachmentPreviewRulesTest {
    private val stored = HistoryAttachment(id = "a", name = "sample.jpg", mime = "image/jpeg", kind = "image", available = true, thumb = true, width = 400, height = 300)
    private val sent = HistoryAttachment(name = "sample.jpg", mime = "image/jpeg", kind = "image", localKey = "local:p1")
    private val pdf = HistoryAttachment(id = "b", name = "report.pdf", mime = "application/pdf", kind = "file", available = true)

    @Test fun aStoredPictureAndAJustSentPictureAreBothPictures() {
        assertEquals(PreviewKind.PICTURE, R.kindOf(stored, true))
        assertEquals(PreviewKind.PICTURE, R.kindOf(sent, true))
        assertEquals("a", R.previewKey(stored))
        assertEquals("local:p1", R.previewKey(sent))
    }

    @Test fun withoutALoaderOrAKeyAnImageStaysAChip() {
        assertEquals(PreviewKind.CHIP, R.kindOf(stored, false))
        assertEquals(PreviewKind.CHIP, R.kindOf(sent.copy(localKey = null), true))
        assertEquals(PreviewKind.CHIP, R.kindOf(stored.copy(thumb = false), true))
        // a format the platforms cannot decode is never a local picture
        assertEquals(PreviewKind.CHIP, R.kindOf(sent.copy(mime = "image/heic"), true))
    }

    @Test fun documentsGetACardOthersAChip() {
        assertEquals(PreviewKind.FILE_CARD, R.kindOf(pdf, false))
        assertEquals(PreviewKind.FILE_CARD, R.kindOf(pdf.copy(available = false), true))
        assertEquals(PreviewKind.FILE_CARD, R.kindOf(HistoryAttachment(name = "x.docx"), true))
        assertEquals(PreviewKind.CHIP, R.kindOf(HistoryAttachment(name = "x.zip", mime = "application/zip"), true))
        assertEquals(PreviewKind.CHIP, R.kindOf(HistoryAttachment(name = "noext"), true))
    }

    @Test fun familyFromMimeOrExtension() {
        assertEquals(FileFamily.PDF, R.familyOf(null, "A.PDF"))
        assertEquals(FileFamily.WORD, R.familyOf("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "x"))
        assertEquals(FileFamily.SHEET, R.familyOf(null, "t.xlsx"))
        assertEquals(FileFamily.SLIDES, R.familyOf("application/vnd.ms-powerpoint", "x"))
        assertEquals(FileFamily.TEXT, R.familyOf("text/plain; charset=utf-8", "x"))
        assertEquals(FileFamily.OTHER, R.familyOf("application/zip", "x.zip"))
    }

    @Test fun gridRules() {
        assertEquals(listOf(1, 1, 2, 3, 2, 3, 3), (0..6).map { R.gridColumns(it) })
        assertEquals(0, R.tileDp(1))
        assertEquals(120, R.tileDp(2))
        assertEquals(88, R.tileDp(3))
        assertEquals(120, R.tileDp(4))
        assertEquals(88, R.tileDp(5))
        // the widest row of tiles fits the narrowest bubble (0.82 of a 360 dp phone) with its 6 dp gaps
        assertTrue(3 * R.tileDp(3) + 2 * 6 <= (360 * 0.82).toInt())
        assertTrue(2 * R.tileDp(2) + 6 <= (360 * 0.82).toInt())
    }

    @Test fun ratioFallsBackAndStaysInTheBand() {
        assertEquals(4f / 3f, R.ratio(null, null))
        assertEquals(1f, R.ratio(0, 10, fallback = 1f))
        assertEquals(2.2f, R.ratio(3000, 100))
        assertEquals(0.5f, R.ratio(100, 3000))
    }

    @Test fun localKeysCapsAndDismiss() {
        val png = PendingAttachment("p1", "uri", "a.png", "image/png", 10L)
        assertEquals("local:p1", R.localKeyFor(png))
        assertNull(R.localKeyFor(png.copy(mime = "application/pdf")))
        assertNull(R.localKeyFor(png.copy(mime = "image/svg+xml")))
        assertTrue(R.isLocalKey("local:p1"))
        assertFalse(R.isLocalKey("0123abcd"))
        assertFalse(R.isLocalKey(null))
        assertTrue(R.MAX_LOCAL_FILE_BYTES < R.MAX_LOCAL_TOTAL_BYTES)
        assertTrue(R.shouldDismiss(-200f))
        assertFalse(R.shouldDismiss(40f))
    }

    @Test fun aGoneLocalPictureGivesNullNotACrash() = runTest {
        assertNull(AttachmentImageLoader(local = { null }) { _, _ -> error("must not be fetched") }.load("local:p1", thumb = true))
        assertNull(AttachmentImageLoader(local = { byteArrayOf(1, 2) }) { _, _ -> error("must not be fetched") }.load("local:p1", thumb = false))
    }
}
