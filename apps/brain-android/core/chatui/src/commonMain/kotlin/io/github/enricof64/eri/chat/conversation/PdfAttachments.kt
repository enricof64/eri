// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.HistoryAttachment

/** Pure rules for opening a PDF attachment inside the app (chat bubble, mail card) instead of handing a link to the system. */
object PdfAttachments {
    /** Same ceiling as the cited-document viewer: a larger file is not downloaded into memory. */
    const val MAX_BYTES = 50 * 1024 * 1024

    fun isPdf(name: String?, mime: String?, kind: String?): Boolean =
        kind.equals("pdf", true) || mime?.substringBefore(';')?.trim().equals("application/pdf", true) ||
            (mime.isNullOrBlank() && name?.trim()?.endsWith(".pdf", true) == true)

    fun isPdf(a: HistoryAttachment): Boolean = isPdf(a.name, a.mime, a.kind)

    /** The bytes are worth handing to a renderer: not empty, within [MAX_BYTES] and carrying the `%PDF` header near the start. */
    fun acceptable(bytes: ByteArray?): Boolean {
        if (bytes == null || bytes.isEmpty() || bytes.size > MAX_BYTES) return false
        val head = minOf(bytes.size - 4, 1024)
        for (i in 0..head) {
            if (bytes[i] == '%'.code.toByte() && bytes[i + 1] == 'P'.code.toByte() && bytes[i + 2] == 'D'.code.toByte() && bytes[i + 3] == 'F'.code.toByte()) return true
        }
        return false
    }
}
