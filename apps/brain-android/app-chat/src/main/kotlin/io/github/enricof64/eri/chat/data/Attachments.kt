package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.history.HistoryAttachment
import io.github.enricof64.eri.shared.model.ClientMessage
import java.util.Base64

/** A file or photo chosen for the next turn (bytes are read only when sending). */
data class PendingAttachment(
    val id: String,
    /** `content://` URI (or a path in tests). */
    val uri: String,
    val name: String,
    val mime: String,
    val size: Long?,
) {
    val isImage: Boolean get() = mime.startsWith("image/")

    fun toHistory() = HistoryAttachment(name = name, mime = mime, size = size, kind = if (isImage) "image" else "file")
}

class AttachmentBytes(val name: String, val mime: String, val bytes: ByteArray)

/** Limits of SPEC §13.1 (server defaults): 5 files per turn. */
object AttachmentRules {
    const val MAX_FILES = 5
    const val MAX_BYTES = 50L * 1024 * 1024
    /** Under this size one `file` message; above, `file_start` → chunks → `file_end`. */
    const val SINGLE_MESSAGE_BYTES = 512 * 1024
    /** Decoded bytes per `file_chunk` (the server accepts up to 1 MB). */
    const val CHUNK_BYTES = 768 * 1024

    /** The WS messages that carry [file] for [turnId], in order (SPEC §13.1). */
    fun messages(turnId: String, file: AttachmentBytes): List<ClientMessage> {
        val enc = Base64.getEncoder()
        if (file.bytes.size <= SINGLE_MESSAGE_BYTES) {
            return listOf(ClientMessage.File(turnId, file.name, file.mime, enc.encodeToString(file.bytes)))
        }
        val out = mutableListOf<ClientMessage>(ClientMessage.FileStart(turnId, file.name, file.mime, file.bytes.size.toLong()))
        var off = 0
        while (off < file.bytes.size) {
            val end = minOf(off + CHUNK_BYTES, file.bytes.size)
            out += ClientMessage.FileChunk(turnId, enc.encodeToString(file.bytes.copyOfRange(off, end)))
            off = end
        }
        out += ClientMessage.FileEnd(turnId)
        return out
    }
}
