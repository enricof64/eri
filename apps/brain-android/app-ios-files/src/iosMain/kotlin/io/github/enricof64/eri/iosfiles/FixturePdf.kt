// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

/**
 * A small VALID PDF with invented text, one page per entry of [pages] (each page is a title and a few lines), so the demo can show the
 * viewer for real. Built by hand: the cross-reference table is computed from the byte offsets, so a strict reader opens it too.
 */
internal fun inventedPdf(title: String, pages: List<List<String>>): ByteArray {
    val objs = ArrayList<String>()
    // 1 catalog, 2 pages, 3 font, then (page, content) pairs from 4
    val kids = pages.indices.joinToString(" ") { "${4 + it * 2} 0 R" }
    objs += "<< /Type /Catalog /Pages 2 0 R >>"
    objs += "<< /Type /Pages /Kids [$kids] /Count ${pages.size} >>"
    objs += "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    pages.forEachIndexed { i, lines ->
        val text = buildString {
            append("BT /F1 22 Tf 56 760 Td (${esc(title)}) Tj ET\n")
            append("BT /F1 11 Tf 56 735 Td (Page ${i + 1} of ${pages.size}  -  invented data) Tj ET\n")
            lines.forEachIndexed { n, l -> append("BT /F1 14 Tf 56 ${690 - n * 26} Td (${esc(l)}) Tj ET\n") }
        }
        objs += "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents ${5 + i * 2} 0 R >>"
        objs += "<< /Length ${text.length} >>\nstream\n${text}endstream"
    }
    val out = StringBuilder("%PDF-1.4\n")
    val offsets = ArrayList<Int>()
    objs.forEachIndexed { i, body -> offsets += out.length; out.append("${i + 1} 0 obj\n$body\nendobj\n") }
    val xref = out.length
    out.append("xref\n0 ${objs.size + 1}\n0000000000 65535 f \n")
    offsets.forEach { out.append(it.toString().padStart(10, '0')).append(" 00000 n \n") }
    out.append("trailer\n<< /Size ${objs.size + 1} /Root 1 0 R >>\nstartxref\n$xref\n%%EOF\n")
    return out.toString().encodeToByteArray()
}

private fun esc(s: String) = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
