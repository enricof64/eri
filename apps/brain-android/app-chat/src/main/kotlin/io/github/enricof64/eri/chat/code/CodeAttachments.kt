// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

import android.content.Context
import android.graphics.Bitmap
import android.net.Uri
import android.provider.MediaStore
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Android half of the code view model (:core:chatui keeps the logic): content provider, OutputStream, Bitmap. */

/** Read a picked file (SPEC §25.18) and add it to the pending list. */
fun CodeViewModel.pickAttachment(context: Context, uri: Uri, limitMessage: String, onToast: (String) -> Unit) {
    pickAttachmentWith(uri.toString(), limitMessage, onToast) {
        val res = context.contentResolver
        // the provider query and the read off the main thread, the read capped (report-2 #6)
        val name = withContext(Dispatchers.IO) {
            try {
                res.query(uri, arrayOf(MediaStore.MediaColumns.DISPLAY_NAME), null, null)?.use { c ->
                    if (c.moveToFirst()) c.getString(0) else null
                }
            } catch (e: Exception) {
                null
            }
        }
        val bytes = withContext(Dispatchers.IO) { res.openInputStream(uri)?.use { readCapped(it, MAX_ATTACHMENT_BYTES) } }
        name to bytes
    }
}

/**
 * SPEC §137: «Scarica» on a file the agent shared. [save] creates the
 * destination (Downloads on the phone) and streams into it; the outcome
 * goes to [onDone] (null = saved) — the UI says so and opens it.
 */
fun CodeViewModel.downloadShared(
    f: io.github.enricof64.eri.chat.conversation.SharedFile,
    save: suspend (suspend (java.io.OutputStream) -> Unit) -> Uri,
    onDone: (Uri?, String?) -> Unit,
) = downloadSharedTo(f, { writer -> save { out -> writer { b, n -> out.write(b, 0, n) } } }, onDone)

/** «Scarica» on a workspace file: [save] creates the destination and streams into it. */
suspend fun CodeViewModel.downloadFile(
    src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String,
    save: suspend (suspend (java.io.OutputStream) -> Unit) -> Uri,
): Uri = downloadFileTo(src, path) { writer -> save { out -> writer { b, n -> out.write(b, 0, n) } } }

/** Load one uploaded image for the bubble (SPEC §25.18), downsampled. */
fun CodeViewModel.loadAttachmentImage(sid: String, name: String, onResult: (Bitmap?) -> Unit) {
    viewModelScope.launch {
        onResult(attachmentBytes(sid, name)?.let { decodeSampled(it, 1024) })
    }
}

/** The runner's cap per uploaded file (SPEC §25.18: 25 MB). */
internal const val MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024

/** A picked file over [MAX_ATTACHMENT_BYTES]: refused before it is all in memory. */
class AttachmentTooLargeException(max: Int) : java.io.IOException("file too large (max ${max / (1024 * 1024)} MB)")

/**
 * Reads at most [max] bytes; one more means the file is too big
 * ([AttachmentTooLargeException]), so a huge file is never read whole.
 */
internal fun readCapped(input: java.io.InputStream, max: Int): ByteArray {
    val out = java.io.ByteArrayOutputStream()
    val buf = ByteArray(64 * 1024)
    var total = 0L
    while (true) {
        val n = input.read(buf, 0, minOf(buf.size.toLong(), max + 1L - total).toInt())
        if (n < 0) break
        total += n
        if (total > max) throw AttachmentTooLargeException(max)
        out.write(buf, 0, n)
    }
    return out.toByteArray()
}

/**
 * Downsample an image to display it (SPEC §25.18): Android's own decoder, no
 * extra dependency. `null` when the bytes are not a decodable image.
 */
/** Internal: the composer's chips also downsample pending thumbnails (SPEC §25.18). */
internal fun decodeSampled(bytes: ByteArray, maxDimPx: Int): Bitmap? = try {
    val bounds = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
    android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
    var sample = 1
    while (bounds.outWidth / sample > maxDimPx || bounds.outHeight / sample > maxDimPx) sample *= 2
    android.graphics.BitmapFactory.decodeByteArray(bytes, 0, bytes.size,
        android.graphics.BitmapFactory.Options().apply { inSampleSize = sample })
} catch (e: Exception) {
    null
}
