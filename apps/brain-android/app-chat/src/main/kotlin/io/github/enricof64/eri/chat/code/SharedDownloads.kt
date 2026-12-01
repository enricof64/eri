// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

import android.app.DownloadManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import io.github.enricof64.eri.chat.conversation.SharedFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.OutputStream

/**
 * SPEC §137: a file ERI Code's agent shared, saved into the public Downloads
 * (MediaStore, no storage permission on API 29+), streamed: an APK of
 * hundreds of MB never sits in memory.
 *
 * The app does NOT declare `REQUEST_INSTALL_PACKAGES` (on purpose, no new
 * risky permission): an APK is not handed to the installer from here, the
 * system Downloads view opens instead, and a tap on the file there installs
 * it (the installer's source is then the Files app). Other files open in
 * the app the person picks.
 */
object SharedDownloads {

    /** The name the file gets in Downloads: no path, no hidden name, at most 120 chars. */
    fun safeName(name: String): String {
        val n = name.substringAfterLast('/').replace(Regex("[^A-Za-z0-9._+-]+"), "_").trim('.', '_')
        return n.ifEmpty { "file" }.take(120)
    }

    /**
     * Creates the Downloads entry, lets [write] fill it, publishes it.
     * On failure the half-written entry is removed and the error rethrown.
     */
    suspend fun save(context: Context, f: SharedFile, write: suspend (OutputStream) -> Unit): Uri = withContext(Dispatchers.IO) {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, safeName(f.name))
            put(MediaStore.Downloads.MIME_TYPE, f.mime.ifBlank { "application/octet-stream" })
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

    /** After the save: the Downloads view for an APK (see above), else the file itself. */
    fun open(context: Context, f: SharedFile, uri: Uri) {
        val intent = if (f.isApk) {
            Intent(DownloadManager.ACTION_VIEW_DOWNLOADS)
        } else {
            Intent(Intent.ACTION_VIEW).setDataAndType(uri, f.mime.ifBlank { "application/octet-stream" })
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        runCatching { context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
    }
}
