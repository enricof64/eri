// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.math.roundToInt

/** One page of the PDF: an already-encoded baseline JPEG (RGB) and its size in pixels. */
class PdfJpegPage(val jpeg: ByteArray, val widthPx: Int, val heightPx: Int)

/** JPEG quality and size presets for the exported PDF: the larger the page and the quality, the bigger the file. */
enum class ScanQuality(val jpegQuality: Int, val maxSide: Int) {
    HIGH(90, 2480), STANDARD(78, 2480), SMALL(65, 1654)
}

/**
 * A multi-page PDF writer with no dependency: each page is one JPEG image (DCTDecode) drawn over a page of [PAGE_WIDTH_PT] points
 * (A4 width) and the height of the picture's aspect, so a page keeps its proportions. Files stay a fraction of what drawing a bitmap
 * through a platform canvas gives, and the JPEG quality is the caller's choice.
 */
object ScanPdf {
    const val PAGE_WIDTH_PT = 595

    fun build(pages: List<PdfJpegPage>): ByteArray {
        require(pages.isNotEmpty()) { "a PDF needs at least one page" }
        val b = Buf()
        val offsets = ArrayList<Int>()
        b.ascii("%PDF-1.4\n"); b.byte(0x25); b.byte(0xE2); b.byte(0xE3); b.byte(0xCF); b.byte(0xD3); b.ascii("\n")
        fun obj(body: () -> Unit) { offsets.add(b.size); b.ascii("${offsets.size} 0 obj\n"); body(); b.ascii("endobj\n") }
        obj { b.ascii("<< /Type /Catalog /Pages 2 0 R >>\n") }
        obj { b.ascii("<< /Type /Pages\n/Count ${pages.size}\n/Kids [${pages.indices.joinToString(" ") { "${3 + 3 * it} 0 R" }}] >>\n") }
        for ((i, p) in pages.withIndex()) {
            val h = (PAGE_WIDTH_PT * p.heightPx.toDouble() / p.widthPx).roundToInt().coerceIn(1, 14400)
            val content = "q $PAGE_WIDTH_PT 0 0 $h 0 0 cm /Im0 Do Q\n"
            obj { b.ascii("<< /Type /Page\n/Parent 2 0 R /MediaBox [0 0 $PAGE_WIDTH_PT $h]\n/Resources << /XObject << /Im0 ${5 + 3 * i} 0 R >> >>\n/Contents ${4 + 3 * i} 0 R >>\n") }
            obj { b.ascii("<< /Length ${content.length} >>\nstream\n$content" + "endstream\n") }
            obj {
                b.ascii("<< /Type /XObject /Subtype /Image /Width ${p.widthPx} /Height ${p.heightPx} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${p.jpeg.size} >>\nstream\n")
                b.bytes(p.jpeg); b.ascii("\nendstream\n")
            }
        }
        val xref = b.size
        b.ascii("xref\n0 ${offsets.size + 1}\n0000000000 65535 f \n")
        for (o in offsets) b.ascii(o.toString().padStart(10, '0') + " 00000 n \n")
        b.ascii("trailer\n<< /Size ${offsets.size + 1} /Root 1 0 R >>\nstartxref\n$xref\n%%EOF\n")
        return b.toByteArray()
    }

    /** Number of pages of a PDF made by [build] (counts the /Type /Page objects; used by tests and sanity checks). */
    fun pageCount(pdf: ByteArray): Int = find(pdf, "/Type /Page\n").size

    /** Byte offsets of [needle] in [hay]. */
    internal fun find(hay: ByteArray, needle: String): List<Int> {
        val n = needle.encodeToByteArray()
        val out = ArrayList<Int>()
        var i = 0
        while (i <= hay.size - n.size) {
            var ok = true
            for (k in n.indices) if (hay[i + k] != n[k]) { ok = false; break }
            if (ok) { out.add(i); i += n.size } else i++
        }
        return out
    }

    private class Buf {
        private var a = ByteArray(1 shl 16)
        var size = 0
            private set
        private fun room(n: Int) { if (size + n > a.size) a = a.copyOf(maxOf(a.size * 2, size + n)) }
        fun byte(v: Int) { room(1); a[size++] = v.toByte() }
        fun ascii(s: String) { room(s.length); for (c in s) a[size++] = c.code.toByte() }
        fun bytes(b: ByteArray) { room(b.size); b.copyInto(a, size); size += b.size }
        fun toByteArray(): ByteArray = a.copyOf(size)
    }
}

/** File names for a scan: what the person typed made safe, always ending in .pdf. */
object ScanNames {
    fun fileName(typed: String, fallback: String): String {
        val cleaned = typed.filter { it.code >= 32 && it !in "/\\:*?\"<>|" }.trim().trimEnd('.').let { if (it.endsWith(".pdf", ignoreCase = true)) it.dropLast(4).trim() else it }
        val base = cleaned.ifEmpty { fallback }.take(120)
        return "$base.pdf"
    }
}
