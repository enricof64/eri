// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import androidx.core.content.IntentCompat
import io.github.enricof64.eri.files.IncomingFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.RandomAccessFile
import java.util.UUID

/**
 * What a share sheet may hand us: a `content://` stream of ANOTHER app. A `file://` URI would let any app make this one copy its own
 * private files (the encrypted token, the cache) into the upload queue, and our own provider authority is never a legitimate source of
 * a share. Pure (strings in, boolean out) so that it is tested on the JVM.
 */
object IncomingUriPolicy {
    fun accepts(scheme: String?, authority: String?, ownPackage: String): Boolean {
        if (!"content".equals(scheme, ignoreCase = true)) return false
        val a = authority?.trim()?.lowercase().orEmpty()
        if (a.isEmpty()) return false
        val own = ownPackage.lowercase()
        return a != own && !a.startsWith("$own.")
    }
}

/**
 * Files sent from another app (the share sheet). The grant that comes with such a URI ends with the receiving screen, and a queued
 * upload can run hours later: so each stream is COPIED to private storage (`files/incoming/<id>/data`) when it arrives and the queue
 * holds a `file:` reference to the copy. [sweep] deletes the copies of jobs that are over (done, cancelled, dismissed); a copy
 * younger than an hour is kept so a file that has just arrived is never swept before its job is saved.
 */
class AndroidIncomingFiles(private val context: Context) {
    private val root get() = File(context.filesDir, "incoming")

    /** The files of a `SEND` / `SEND_MULTIPLE` intent, copied. A stream that cannot be read is left out, the others still go. */
    suspend fun receive(intent: Intent): List<IncomingFile> = receiveBatch(intent).files

    /** [files] that were copied and how many streams could not be ([failed]: no room, a grant that ended, a file that vanished). */
    class Batch(val files: List<IncomingFile>, val failed: Int)

    /** Like [receive], but says how many files did not make it, so the screen never silently shows fewer than were sent. */
    suspend fun receiveBatch(intent: Intent): Batch = withContext(Dispatchers.IO) {
        val uris: List<Uri> = when (intent.action) {
            Intent.ACTION_SEND -> listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
            Intent.ACTION_SEND_MULTIPLE -> IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
            else -> emptyList()
        }
        val copies = uris.filter { IncomingUriPolicy.accepts(it.scheme, it.authority, context.packageName) }
            .map { u -> try { copy(u) } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { null } }
        Batch(copies.filterNotNull(), copies.count { it == null })
    }

    private fun copy(uri: Uri): IncomingFile? {
        val name = displayName(uri)
        val dir = File(root, UUID.randomUUID().toString()).also { it.mkdirs() }
        val out = File(dir, "data")
        var done = false
        // a copy that stops half way (no room, a grant that ended) must not stay behind until the sweep
        try {
            val ok = context.contentResolver.openInputStream(uri)?.use { input -> out.outputStream().use { input.copyTo(it) }; true } ?: false
            if (!ok) return null
            done = true
            return IncomingFile(name, out.length(), FILE_PREFIX + out.absolutePath)
        } finally {
            if (!done) dir.deleteRecursively()
        }
    }

    private fun displayName(uri: Uri): String {
        val fromProvider = runCatching {
            context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c -> if (c.moveToFirst()) c.getString(0) else null }
        }.getOrNull()
        // never a path: the name goes into a path of the server
        return (fromProvider ?: uri.lastPathSegment.orEmpty()).substringAfterLast('/').replace('\u0000', ' ').trim().ifEmpty { "file" }
    }

    /** A file the app made itself (a scan, a new text file): written to private storage the same way, so the queue reads it like any copy. */
    fun stage(name: String, write: (File) -> Unit): IncomingFile {
        val dir = File(root, UUID.randomUUID().toString()).also { it.mkdirs() }
        val out = File(dir, "data")
        write(out)
        val clean = name.substringAfterLast('/').replace('\u0000', ' ').trim().ifEmpty { "file" }
        return IncomingFile(clean, out.length(), FILE_PREFIX + out.absolutePath)
    }

    /** Reads [max] bytes of a copy from [offset]; empty when it is gone or is not one of ours. */
    fun read(ref: String, offset: Long, max: Int): ByteArray {
        val f = File(ref.removePrefix(FILE_PREFIX))
        // only what this class wrote: a forged reference must not read another file of the app
        if (!f.canonicalPath.startsWith(root.canonicalPath + File.separator) || !f.isFile) return ByteArray(0)
        RandomAccessFile(f, "r").use { r ->
            if (offset >= r.length()) return ByteArray(0)
            r.seek(offset)
            val buf = ByteArray(max)
            var n = 0
            while (n < max) { val k = r.read(buf, n, max - n); if (k <= 0) break; n += k }
            return if (n == max) buf else buf.copyOf(n)
        }
    }

    /** Deletes every copy that no job in [activeSources] refers to and that is older than an hour. */
    fun sweep(activeSources: Collection<String>, nowMs: Long) {
        val keep = activeSources.filter { it.startsWith(FILE_PREFIX) }.map { File(it.removePrefix(FILE_PREFIX)).parentFile?.canonicalPath }.toSet()
        root.listFiles()?.forEach { d ->
            if (d.isDirectory && d.canonicalPath !in keep && nowMs - d.lastModified() > 60 * 60 * 1000L) d.deleteRecursively()
        }
    }

    /** Deletes the copy [ref] names (and its folder), only if it is one of ours. */
    fun discard(ref: String) {
        if (!ref.startsWith(FILE_PREFIX)) return
        val dir = File(ref.removePrefix(FILE_PREFIX)).parentFile ?: return
        if (dir.canonicalPath.startsWith(root.canonicalPath + File.separator)) dir.deleteRecursively()
    }

    /** Deletes every copy (nobody is signed in any more). */
    fun deleteAll() { root.deleteRecursively() }

    companion object { const val FILE_PREFIX = "file:" }
}
