// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import android.app.DownloadManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import io.github.enricof64.eri.shared.history.CodeFiles
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.OutputStream

/**
 * SPEC §147 (as §137's share_file cards): a file of the server saved into the
 * public Downloads through MediaStore (no storage permission on API 29+),
 * streamed — an APK of hundreds of MB never sits in memory. A failed download
 * leaves no half file.
 *
 * No `REQUEST_INSTALL_PACKAGES` (no new risky permission): for an APK the
 * system Downloads view opens, where a tap installs it; any other file opens
 * in the app the person picks.
 */
object FileDownloads {

    fun isApk(name: String, mime: String): Boolean =
        mime == "application/vnd.android.package-archive" || name.lowercase().endsWith(".apk")

    /** Creates the Downloads entry, lets [write] fill it, publishes it; on failure removes it and rethrows. */
    suspend fun save(context: Context, name: String, mime: String, write: suspend (OutputStream) -> Unit): Uri =
        withContext(Dispatchers.IO) {
            val resolver = context.contentResolver
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, CodeFiles.safeName(name))
                put(MediaStore.Downloads.MIME_TYPE, mime.ifBlank { "application/octet-stream" })
                put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw IllegalStateException("Downloads not available")
            try {
                val out = resolver.openOutputStream(uri, "w") ?: throw IllegalStateException("Downloads not writable")
                out.use { write(it) }
                resolver.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
                uri
            } catch (e: Throwable) {
                runCatching { resolver.delete(uri, null, null) }
                throw e
            }
        }

    /** After the save: the Downloads view for an APK, else the file itself. */
    fun open(context: Context, name: String, mime: String, uri: Uri) {
        val intent = if (isApk(name, mime)) {
            Intent(DownloadManager.ACTION_VIEW_DOWNLOADS)
        } else {
            Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime.ifBlank { "application/octet-stream" })
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        runCatching { context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    }
}
