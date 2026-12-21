// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.data

import androidx.compose.ui.graphics.ImageBitmap
import io.github.enricof64.eri.shared.history.HistoryAttachment
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

/** A file or photo chosen for the next turn (bytes are read only when sending). */
data class PendingAttachment(
    val id: String,
    /** `content://` URI on Android, a temporary file path on iOS (or a path in tests). */
    val uri: String,
    val name: String,
    val mime: String,
    val size: Long?,
    /** A small preview of a photo, when the platform made one (iOS); the chip shows the file icon without it. */
    val thumb: ImageBitmap? = null,
) {
    val isImage: Boolean get() = mime.startsWith("image/")

    /** [localKey] (SPEC §666): the key of the bytes kept for the bubble's picture; null = the bubble shows the plain chip. */
    fun toHistory(localKey: String? = null) = HistoryAttachment(name = name, mime = mime, size = size, kind = if (isImage) "image" else "file", localKey = localKey)
}

/** Where a picked file is on its way to being sendable: being read from its provider, read, or unreadable (SPEC §13.1). */
enum class AttachmentLoad { READING, READY, FAILED }

class AttachmentBytes(val name: String, val mime: String, val bytes: ByteArray)

/** Limits of SPEC §13.1 (server defaults): 5 files per turn. */
object AttachmentRules {
    /** Fallbacks: the server defaults, used until (or unless) the registry reports its own limits. */
    const val MAX_FILES = 5
    const val MAX_BYTES = 50L * 1024 * 1024

    @kotlin.concurrent.Volatile private var files: Int = MAX_FILES
    @kotlin.concurrent.Volatile private var bytes: Long = MAX_BYTES

    /** The limits in force: the server's (SPEC §839.5) when it sent them, else the constants above. */
    val maxFiles: Int get() = files
    val maxBytes: Long get() = bytes

    /** Take the server's limits; a missing or non-positive value keeps the fallback. */
    fun configure(maxFiles: Int?, maxBytes: Long?) {
        files = maxFiles?.takeIf { it > 0 } ?: MAX_FILES
        bytes = maxBytes?.takeIf { it > 0 } ?: MAX_BYTES
    }
    /** Under this size one `file` message; above, `file_start` → chunks → `file_end`. */
    const val SINGLE_MESSAGE_BYTES = 512 * 1024
    /** Decoded bytes per `file_chunk` (the server accepts up to 1 MB). */
    const val CHUNK_BYTES = 768 * 1024

    /** The WS messages that carry [file] for [turnId], in order (SPEC §13.1). */
    @OptIn(ExperimentalEncodingApi::class)
    fun messages(turnId: String, file: AttachmentBytes): List<ClientMessage> {
        val enc = Base64.Default
        if (file.bytes.size <= SINGLE_MESSAGE_BYTES) {
            return listOf(ClientMessage.File(turnId, file.name, file.mime, enc.encode(file.bytes)))
        }
        val out = mutableListOf<ClientMessage>(ClientMessage.FileStart(turnId, file.name, file.mime, file.bytes.size.toLong()))
        var off = 0
        while (off < file.bytes.size) {
            val end = minOf(off + CHUNK_BYTES, file.bytes.size)
            out += ClientMessage.FileChunk(turnId, enc.encode(file.bytes.copyOfRange(off, end)))
            off = end
        }
        out += ClientMessage.FileEnd(turnId)
        return out
    }

    /** What a file read may do, given the size the file system reports right before it (not the one noted at pick time, which can be stale or unknown). */
    enum class ReadCheck { OK, UNREADABLE, TOO_BIG }

    /** Checked BEFORE the bytes are loaded, so an oversized file is never allocated: [onDisk] null = the file is not there or cannot be inspected. */
    fun checkReadable(onDisk: Long?, limit: Long = maxBytes): ReadCheck = when {
        onDisk == null || onDisk < 0 -> ReadCheck.UNREADABLE
        onDisk > limit -> ReadCheck.TOO_BIG
        else -> ReadCheck.OK
    }

    /**
     * A picker that cannot limit the selection (iOS' document picker) hands over more files than there is room for ([room]). Keeps the first
     * `room + 1`: the one extra is what makes [add] say «too many» as usual, and is dropped there. The rest never get processed: the
     * caller deletes them. Returns (kept, surplus).
     */
    fun <T> capPicked(items: List<T>, room: Int): Pair<List<T>, List<T>> {
        val keep = (room.coerceAtLeast(0) + 1).coerceAtMost(items.size)
        return items.take(keep) to items.drop(keep)
    }

    /** Why a picked file was not added. */
    enum class Issue { TOO_MANY, TOO_BIG }

    /** [cur] plus [items]: no duplicates (same [PendingAttachment.uri]), at most [MAX_FILES], none over [MAX_BYTES]. */
    data class Added(val list: List<PendingAttachment>, val issues: Set<Issue>)

    fun add(cur: List<PendingAttachment>, items: List<PendingAttachment>): Added {
        val issues = mutableSetOf<Issue>()
        val out = cur.toMutableList()
        for (n in items) {
            if (out.any { it.uri == n.uri }) continue
            if ((n.size ?: 0L) > maxBytes) { issues += Issue.TOO_BIG; continue }
            if (out.size >= maxFiles) { issues += Issue.TOO_MANY; continue }
            out += n
        }
        return Added(out, issues)
    }
}
