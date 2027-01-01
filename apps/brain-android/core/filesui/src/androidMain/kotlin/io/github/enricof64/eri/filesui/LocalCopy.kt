// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.ContentCheck
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.LocalFile
import io.github.enricof64.eri.files.LocalFileIndex
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex

/** One download per destination at a time: the list's thumbnail and the viewer can ask for the same file together. */
internal class LocalCopyGate {
    private val locks = ConcurrentHashMap<String, Mutex>()
    fun lockFor(key: String): Mutex = locks.getOrPut(key) { Mutex() }
}

/**
 * Moves the finished `.part` onto [out]. A failed rename is not fatal when [out] already holds the whole file (a copy that was
 * finished by someone else); otherwise a plain copy is tried, and only then the failure is reported as an error the caller handles.
 */
internal fun finishLocalCopy(part: File, out: File, size: Long) {
    if (out.isFile && out.length() == size) { part.delete(); return }
    out.delete()
    if (part.renameTo(out)) return
    if (out.isFile && out.length() == size) { part.delete(); return }
    val copied = runCatching { part.copyTo(out, overwrite = true); true }.getOrDefault(false)
    if (copied && out.length() == size) { part.delete(); return }
    out.delete()
    throw FilesError.LocalCopy("cannot finish the local copy")
}

/** What the person is told when a local copy fails for a reason that is not already a [FilesError]: disk full, storage or index errors. */
internal fun Throwable.asLocalCopyError(): FilesError = this as? FilesError ?: FilesError.LocalCopy(message ?: javaClass.simpleName, this)

/**
 * Where the local copies live. Copies of items the person keeps "on this phone" (pinned) go to [pinnedDir], app storage the system does
 * not empty; the rest goes to [cacheDir], which Android may clear when space is short. A file name is resolved in both.
 */
internal class LocalCopyStore(private val cacheDir: File, private val pinnedDir: File) {
    fun dirFor(pinned: Boolean): File = (if (pinned) pinnedDir else cacheDir).also { it.mkdirs() }

    /** The existing file of [name], pinned folder first; null when it is in neither. */
    fun resolve(name: String): File? = listOf(pinnedDir, cacheDir).map { File(it, name) }.firstOrNull { it.isFile }

    /** Removes [name] from both folders. */
    fun delete(name: String) { File(pinnedDir, name).delete(); File(cacheDir, name).delete() }

    /** Whether [f] is a file of this store (the only ones a handle may name). */
    fun owns(f: File): Boolean {
        val c = f.canonicalPath
        return listOf(pinnedDir, cacheDir).any { c.startsWith(it.canonicalPath + File.separator) }
    }

    /** Moves the cache copy [name] to the pinned folder (rename, or copy then delete); returns the file where it is now, null when there is none. */
    fun moveToPinned(name: String): File? {
        val target = File(dirFor(true), name)
        val src = File(cacheDir, name)
        if (target.isFile) { src.delete(); return target }
        if (!src.isFile) return null
        if (!src.renameTo(target)) {
            val ok = runCatching { src.copyTo(target, overwrite = true); target.length() == src.length() }.getOrDefault(false)
            if (!ok) { target.delete(); return src }
            src.delete()
        }
        return target
    }

    /** One simple migration: copies of pinned items left in the cache by an older version go to the pinned folder. */
    fun migrate(pinnedNames: List<String>) { pinnedNames.forEach { runCatching { moveToPinned(it) } } }
}

/**
 * Finds or downloads [item] and returns a file that EXISTS, or throws a [FilesError]: a download in chunks (a partial file is continued),
 * recorded in [index]. Nothing but a [FilesError] leaves here (a full disk, a storage or index error becomes [FilesError.LocalCopy]),
 * and the file returned is never one the index has just evicted. The caller holds the per-destination lock.
 */
internal suspend fun fetchLocalCopy(
    store: LocalCopyStore, index: LocalFileIndex, backend: FilesBackend, space: String, item: FileItem, name: String,
    nowMs: () -> Long, onProgress: (Float) -> Unit,
): File {
    val pinned = try { index.isPinned(space, item.id) } catch (e: CancellationException) { throw e } catch (e: Exception) { throw e.asLocalCopyError() }
    val dir = store.dirFor(pinned)
    val part = File(dir, "$name.part")
    try {
        index.find(space, item.id, item.etag, nowMs())?.let { f ->
            val have = store.resolve(f.file)
            if (have != null && have.length() == f.size) {
                // a copy kept on this phone belongs in the folder the system does not empty
                return if (pinned && have.parentFile?.canonicalPath != dir.canonicalPath) store.moveToPinned(f.file) ?: have else have
            }
        }
        val out = File(dir, name)
        var offset = if (part.isFile) part.length().coerceAtMost(item.size) else 0L
        if (offset == 0L) part.delete()
        val chunk = 1L shl 20
        // every piece must be of THIS revision, and the whole must match the server's hash (a file replaced mid-download never becomes a copy)
        val check = ContentCheck(item.hash)
        if (offset > 0) part.inputStream().use { ins ->
            check.feedExisting(offset) { _, max -> val buf = ByteArray(max); val n = ins.read(buf); if (n <= 0) ByteArray(0) else buf.copyOf(n) }
        }
        FileOutputStream(part, offset > 0).buffered().use { o ->
            while (offset < item.size) {
                val b = backend.readContentOf(space, item.id, item.etag, offset, minOf(chunk, item.size - offset))
                if (b.isEmpty()) break
                check.feed(b)
                o.write(b); offset += b.size
                onProgress(if (item.size > 0) offset.toFloat() / item.size else 1f)
            }
        }
        if (offset != item.size) throw FilesError.LocalCopy("the server stopped before the end of the file")
        check.verify()
        finishLocalCopy(part, out, item.size)
        val drop = index.record(LocalFile(space, item.id, item.etag, name, out.length(), nowMs()))
        // the index never evicts the copy just recorded; even so, a name that is this file is never deleted
        drop.filter { it != name }.forEach { store.delete(it) }
        if (!out.isFile || out.length() != item.size) throw FilesError.LocalCopy("the local copy is gone")
        return out
    } catch (e: CancellationException) {
        part.delete()
        throw e
    } catch (e: Exception) {
        // a partial file of a failed write (a full disk) is not kept; a partial one of a network error is (it resumes)
        // a piece of another revision or bytes that fail the hash are not worth continuing either
        if (e !is FilesError || e is FilesError.Stale || e is FilesError.HashMismatch) part.delete()
        throw e.asLocalCopyError()
    }
}
