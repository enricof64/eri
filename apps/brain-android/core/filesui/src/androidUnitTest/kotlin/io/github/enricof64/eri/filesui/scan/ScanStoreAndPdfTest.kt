// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import java.awt.image.BufferedImage
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.file.Files
import javax.imageio.ImageIO
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ScanStoreAndPdfTest {
    private fun tmp(): File = Files.createTempDirectory("scan-store").toFile()

    @Test fun saveNeverDeletesAPhotoThatIsStillArriving() {
        val dir = tmp()
        val store = ScanStore(dir)
        File(dir, "a.jpg").writeText("a"); File(dir, "b.jpg").writeText("b")
        store.save(ScanSession(listOf(ScanPage("a.jpg", Quad.fullFrame()))), 1)
        assertTrue(File(dir, "b.jpg").exists(), "b.jpg is not a page yet but must survive a save")
        // an older save arriving late is dropped
        store.save(ScanSession(), 0)
        assertEquals(listOf("a.jpg"), store.load().pages.map { it.file })
        dir.deleteRecursively()
    }

    @Test fun openingSweepsOrphansAndMissingPhotosAreDropped() {
        val dir = tmp()
        val store = ScanStore(dir)
        File(dir, "a.jpg").writeText("a"); File(dir, "orphan.jpg").writeText("x")
        store.save(ScanSession(listOf(ScanPage("a.jpg", Quad.fullFrame()), ScanPage("gone.jpg", Quad.fullFrame()))), 1)
        assertEquals(listOf("a.jpg"), store.load(sweep = true).pages.map { it.file })
        assertTrue(!File(dir, "orphan.jpg").exists()); assertTrue(File(dir, "a.jpg").exists())
        store.clear(); assertTrue(store.load().pages.isEmpty())
        dir.deleteRecursively()
    }

    /** Builds a 2-page PDF from real JPEGs (the JDK encoder) and leaves it in build/reports for an outside parser to check. */
    @Test fun writesARealTwoPagePdf() {
        val pages = listOf(ScanFilter.ENHANCED, ScanFilter.BLACK_WHITE).mapIndexed { n, f ->
            val sc = SceneGenerator(40L + n).scene()
            val img = ScanFilters.apply(PerspectiveWarp.warp(sc.image, sc.truth, 900), f)
            val bi = BufferedImage(img.width, img.height, BufferedImage.TYPE_INT_RGB)
            bi.setRGB(0, 0, img.width, img.height, img.argb, 0, img.width)
            val out = ByteArrayOutputStream(); ImageIO.write(bi, "jpg", out)
            PdfJpegPage(out.toByteArray(), img.width, img.height)
        }
        val pdf = ScanPdf.build(pages)
        assertEquals(2, ScanPdf.pageCount(pdf))
        File("build/reports").mkdirs(); File("build/reports/sample-scan.pdf").writeBytes(pdf)
    }
}
