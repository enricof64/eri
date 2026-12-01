// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.content.ContentResolver
import android.content.Context
import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.provider.OpenableColumns
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** A file read from the system picker (P1 point 4), ready to hand to
 * [ConversationViewModel.sendImage]/[ConversationViewModel.sendVideo]. */
data class PickedMedia(
    val bytes: ByteArray,
    val filename: String,
    val mimeType: String,
    val widthPx: Int? = null,
    val heightPx: Int? = null,
    val durationMillis: Long? = null,
)

sealed interface PickOutcome {
    data class Ready(val media: PickedMedia) : PickOutcome
    /** [sizeBytes] is `null` when the content provider would not even say how big the file is
     * (rare, but seen on some third-party file providers) — the caller still refuses to read it,
     * since "unknown" is not the same as "known small". */
    data class TooLarge(val sizeBytes: Long?, val maxBytes: Long) : PickOutcome
    data object Failed : PickOutcome
}

/** `ActivityResultContracts.PickVisualMedia` needs NO runtime permission at all — not
 * `READ_MEDIA_IMAGES`/`READ_MEDIA_VIDEO`, not the legacy `READ_EXTERNAL_STORAGE`. It launches the
 * system Photo Picker (or, on a device/skin without one, falls back to `ACTION_GET_CONTENT`
 * itself), and the `Uri` it hands back grants this app a one-shot read grant regardless of any
 * storage permission's own state. The manifest declares none of those on purpose; see the module
 * README/PR description for why, so a future reader does not "fix" an apparent omission. */
suspend fun readPickedImage(context: Context, uri: Uri, maxBytes: Long): PickOutcome =
    readPicked(context, uri, maxBytes) { bytes, mimeType, filename ->
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        PickedMedia(
            bytes = bytes, filename = filename, mimeType = mimeType,
            widthPx = bounds.outWidth.takeIf { it > 0 }, heightPx = bounds.outHeight.takeIf { it > 0 },
        )
    }

suspend fun readPickedVideo(context: Context, uri: Uri, maxBytes: Long): PickOutcome =
    readPicked(context, uri, maxBytes) { bytes, mimeType, filename ->
        val (width, height, duration) = withContext(Dispatchers.IO) { videoMetadata(context, uri) }
        PickedMedia(bytes = bytes, filename = filename, mimeType = mimeType, widthPx = width, heightPx = height, durationMillis = duration)
    }

/** A generic file/PDF attachment (restyle stage 3, Part B — "poter inviare pdf per chat... tipo
 * quello che si può già fare su whatsapp"), from `ActivityResultContracts.OpenDocument()`. No
 * width/height/duration to read (unlike image/video) — same size-check + content-resolver-read
 * shape as [readPickedImage]/[readPickedVideo], via the same [readPicked] helper. */
suspend fun readPickedFile(context: Context, uri: Uri, maxBytes: Long): PickOutcome =
    readPicked(context, uri, maxBytes) { bytes, mimeType, filename -> PickedMedia(bytes = bytes, filename = filename, mimeType = mimeType) }

private suspend fun readPicked(
    context: Context, uri: Uri, maxBytes: Long,
    build: suspend (bytes: ByteArray, mimeType: String, filename: String) -> PickedMedia,
): PickOutcome = withContext(Dispatchers.IO) {
    val resolver = context.contentResolver
    val size = queryContentLength(resolver, uri)
    if (size == null || size > maxBytes) return@withContext PickOutcome.TooLarge(size, maxBytes)
    runCatching {
        val bytes = resolver.openInputStream(uri)?.use { it.readBytes() } ?: return@withContext PickOutcome.Failed
        val mimeType = resolver.getType(uri) ?: "application/octet-stream"
        val filename = queryDisplayName(resolver, uri) ?: "file"
        build(bytes, mimeType, filename)
    }.fold(onSuccess = { PickOutcome.Ready(it) }, onFailure = { PickOutcome.Failed })
}

/** `null` when the provider won't say — [readPicked] then refuses the file rather than reading
 * an unknown amount of it into memory (see [PickOutcome.TooLarge]'s doc). */
private fun queryContentLength(resolver: ContentResolver, uri: Uri): Long? =
    runCatching {
        resolver.query(uri, arrayOf(OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                val idx = c.getColumnIndex(OpenableColumns.SIZE)
                if (idx >= 0 && !c.isNull(idx)) c.getLong(idx) else null
            } else {
                null
            }
        }
    }.getOrNull()

private fun queryDisplayName(resolver: ContentResolver, uri: Uri): String? =
    runCatching {
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (idx >= 0) c.getString(idx) else null
            } else {
                null
            }
        }
    }.getOrNull()

/** (width, height, durationMillis) — any of the three can be `null` when the extractor does not
 * know (an audio-only "video" container, or a format it cannot parse metadata for); never throws. */
private fun videoMetadata(context: Context, uri: Uri): Triple<Int?, Int?, Long?> {
    val retriever = MediaMetadataRetriever()
    return try {
        retriever.setDataSource(context, uri)
        val width = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull()
        val height = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull()
        val duration = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull()
        Triple(width, height, duration)
    } catch (e: Exception) {
        Triple(null, null, null)
    } finally {
        runCatching { retriever.release() }
    }
}
