// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.filesui.PdfFailure
import io.github.enricof64.eri.filesui.PdfOpenResult
import io.github.enricof64.eri.filesui.canDraw
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.runBlocking
import org.apache.pdfbox.pdmodel.PDDocument
import org.apache.pdfbox.pdmodel.PDPage
import org.apache.pdfbox.pdmodel.common.PDRectangle
import org.apache.pdfbox.pdmodel.encryption.AccessPermission
import org.apache.pdfbox.pdmodel.encryption.StandardProtectionPolicy

class MacPdfEngineTest {
    private fun tmp(): File = Files.createTempDirectory("eri-desktop-pdf").toFile().also { it.deleteOnExit() }

    private fun pdfBytes(pages: List<PDRectangle>, rotate: Int = 0, password: String? = null): ByteArray {
        PDDocument().use { d ->
            pages.forEach { d.addPage(PDPage(it).also { p -> p.rotation = rotate }) }
            if (password != null) {
                val pol = StandardProtectionPolicy("owner-secret", password, AccessPermission())
                pol.encryptionKeyLength = 128
                d.protect(pol)
            }
            val out = java.io.ByteArrayOutputStream(); d.save(out); return out.toByteArray()
        }
    }

    private fun file(bytes: ByteArray) = File(tmp(), "a.pdf").also { it.writeBytes(bytes) }

    @Test fun rendersEveryPageAtTheAskedWidthKeepingTheRatio(): Unit = runBlocking {
        val f = file(pdfBytes(listOf(PDRectangle.A4, PDRectangle.LETTER)))
        val r = MacPdfEngine.open(f.path) as PdfOpenResult.Opened
        assertEquals(2, r.doc.pageCount)
        val p0 = r.doc.render(0, 300)
        assertEquals(300, p0.width)
        assertTrue(kotlin.math.abs((300 * PDRectangle.A4.height / PDRectangle.A4.width).toInt() - p0.height) <= 2)
        assertEquals(300, r.doc.render(1, 300).width)
        r.doc.close()
    }

    @Test fun aTurnedPageIsDrawnLandscape(): Unit = runBlocking {
        val r = MacPdfEngine.open(file(pdfBytes(listOf(PDRectangle.A4), rotate = 90)).path) as PdfOpenResult.Opened
        val p = r.doc.render(0, 400)
        assertTrue(p.height < p.width)
        r.doc.close()
    }

    @Test fun aDamagedFileIsRefusedNotCrashed() {
        assertEquals(PdfOpenResult.Failed(PdfFailure.DAMAGED), MacPdfEngine.open(file("not a pdf at all".encodeToByteArray()).path))
        assertEquals(PdfOpenResult.Failed(PdfFailure.DAMAGED), MacPdfEngine.open(File(tmp(), "missing.pdf").path))
        assertFalse(MacPdfEngine.canDraw(file(ByteArray(0)).path))
    }

    @Test fun aPasswordPdfIsReportedAsSuch() {
        assertEquals(PdfOpenResult.Failed(PdfFailure.PASSWORD), MacPdfEngine.open(file(pdfBytes(listOf(PDRectangle.A4), password = "user-secret")).path))
    }

    @Test fun aPdfWithNoPagesCannotBeDrawn() {
        assertFalse(MacPdfEngine.canDraw(file(pdfBytes(emptyList())).path))
    }

    @Test fun renderingAfterCloseFailsCleanly(): Unit = runBlocking {
        val r = MacPdfEngine.open(file(pdfBytes(listOf(PDRectangle.A4))).path) as PdfOpenResult.Opened
        r.doc.close()
        assertFailsWith<IllegalStateException> { r.doc.render(0, 100) }
    }

    @Test fun theFirstPageMakesAThumbnailOrNothing(): Unit = runBlocking {
        assertEquals(120, assertNotNull(MacPdfEngine.firstPage(file(pdfBytes(listOf(PDRectangle.A4))).path, 120)).width)
        assertNull(MacPdfEngine.firstPage(file(ByteArray(3)).path, 120))
    }

    private val item = FileItem(id = "i1", name = "Quarterly plan.docx", size = 10, etag = "e1")

    @Test fun stagingKeepsOnePreviewPerItemAndDrawsIt() {
        val dir = tmp()
        val host = MacLocalFileHost(dir, open = {}, browse = { true })
        assertTrue(host.canStagePreviewPdf)
        assertTrue(host.canShow(PreviewKind.PDF))
        val pdf = pdfBytes(listOf(PDRectangle.A4))
        val h1 = assertNotNull(host.stagePreviewPdf("nova", item, pdf))
        assertTrue(host.canRender(PreviewKind.PDF, h1))
        val h2 = assertNotNull(host.stagePreviewPdf("nova", item.copy(etag = "e2"), pdf))
        assertFalse(File(h1).exists(), "the old revision's preview goes")
        assertTrue(File(h2).isFile)
        // another item's preview is not touched
        val other = assertNotNull(host.stagePreviewPdf("nova", item.copy(id = "i2"), pdf))
        assertTrue(File(h2).isFile && File(other).isFile)
        host.forget("nova", "i1")
        assertFalse(File(h2).exists()); assertTrue(File(other).isFile)
    }

    @Test fun aJunkPreviewIsNotRenderable() {
        val host = MacLocalFileHost(tmp(), open = {}, browse = { true })
        val h = assertNotNull(host.stagePreviewPdf("nova", item, "junk".encodeToByteArray()))
        assertFalse(host.canRender(PreviewKind.PDF, h))
    }

    @Test fun oldPreviewsArePrunedWithTheCopies() {
        val dir = tmp()
        val db = io.github.enricof64.eri.store.openMacSqlDb(File(dir, "t.db").path, io.github.enricof64.eri.files.FilesSchema)
        val index = io.github.enricof64.eri.files.LocalFileIndex(db, "mac", io.github.enricof64.eri.files.MemoryPinStore()).also { it.keep.days = 1 }
        val host = MacLocalFileHost(File(dir, "local"), open = {}, browse = { true }, index = index)
        val h = assertNotNull(host.stagePreviewPdf("nova", item, pdfBytes(listOf(PDRectangle.A4))))
        host.sweep(index, System.currentTimeMillis())
        assertTrue(File(h).isFile)
        host.sweep(index, System.currentTimeMillis() + 3 * 86_400_000L)
        assertFalse(File(h).exists())
        db.close()
    }
}
