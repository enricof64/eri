// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.phone

import io.github.enricof64.eri.shared.history.BrainDocument
import io.github.enricof64.eri.shared.history.BrainDocumentChunk
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.shared.history.ChatTimer
import io.github.enricof64.eri.shared.history.HistoryMessage

/**
 * Invented data for the screenshot run of SPEC §400 (timer cards, a cited document with its PDF): the fixture chat [CHAT] is not in the
 * list, it is opened by id. The PDF is made here, byte by byte, so the fixture needs no file.
 */
object PhoneFixtures {
    const val CHAT = "fx-phone"
    const val DOC_ID = "fx-doc:lease"
    const val FILE_URL = "/v1/app/document/file?doc_id=fx-doc%3Alease"
    const val PDF_PAGES = 3

    val SOURCE = ChatSource(n = 1, kind = ChatSource.KIND_BRAIN, title = "Lease agreement (example)", docId = DOC_ID, source = "paperless",
        page = 2, quote = "the deposit is returned within two months")

    fun messages(nowSeconds: Double): List<HistoryMessage> = listOf(
        HistoryMessage(id = "p1", seq = 1, role = "user", content = "Start a 5 minute timer for the tea, and tell me what the lease says about the deposit."),
        HistoryMessage(id = "p2", parentId = "p1", seq = 2, role = "assistant",
            content = "Done: the tea timer is running. The lease says the deposit is returned within two months [1].",
            sources = listOf(SOURCE),
            timers = listOf(ChatTimer(id = "fx-timer-1", label = "Tea", durationS = 300, startedAt = nowSeconds - 20, endsAt = nowSeconds + 280,
                remainingS = 280, state = ChatTimer.RUNNING, phone = true, phoneState = "set"))),
    )

    fun document(): BrainDocument = BrainDocument(
        title = "Lease agreement (example)",
        chunks = listOf(
            BrainDocumentChunk(text = "Article 1. The tenant rents the flat described above for a term of three years.", index = 0, pageStart = 1),
            BrainDocumentChunk(text = "Article 7. At the end of the lease, and once the keys are returned, the deposit is returned within two months, " +
                "less any amount owed for repairs.", index = 1, pageStart = 2),
            BrainDocumentChunk(text = "Article 9. Either party may end the lease with three months of notice.", index = 2, pageStart = 3),
        ),
        fileUrl = FILE_URL,
    )

    /** A valid three-page PDF (one line of text per page), with a correct cross-reference table. */
    fun pdf(): ByteArray {
        val objects = mutableListOf<String>()
        objects += "<< /Type /Catalog /Pages 2 0 R >>"
        objects += "<< /Type /Pages /Kids [${(0 until PDF_PAGES).joinToString(" ") { "${4 + it * 2} 0 R" }}] /Count $PDF_PAGES >>"
        objects += "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        for (p in 0 until PDF_PAGES) {
            objects += "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << /Font << /F1 3 0 R >> >> /Contents ${5 + p * 2} 0 R >>"
            val stream = "BT /F1 24 Tf 40 100 Td (Lease - page ${p + 1}) Tj ET"
            objects += "<< /Length ${stream.length} >>\nstream\n$stream\nendstream"
        }
        val sb = StringBuilder("%PDF-1.4\n")
        val offsets = mutableListOf<Int>()
        objects.forEachIndexed { i, body ->
            offsets += sb.length
            sb.append("${i + 1} 0 obj\n$body\nendobj\n")
        }
        val xref = sb.length
        sb.append("xref\n0 ${objects.size + 1}\n0000000000 65535 f \n")
        offsets.forEach { sb.append(it.toString().padStart(10, '0')).append(" 00000 n \n") }
        sb.append("trailer\n<< /Size ${objects.size + 1} /Root 1 0 R >>\nstartxref\n$xref\n%%EOF\n")
        return sb.toString().encodeToByteArray()
    }
}
