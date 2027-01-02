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
 * Where the local copies live. Every copy the person opened stays in app storage the system does not empty ([dir], `filesDir`): it
 * is removed by the app's own policy (days since the last use, and the size quota), never by Android clearing the cache. Copies of
 * items kept "on this phone" (pinned) go to [pinnedDir], also app storage, and are never removed by that policy.
 * [legacyDir] is where older versions put the unpinned copies (the cache folder, which the system may empty): it is still
 * read, and [migrateLegacy] moves what is left there to [dir]. A file name is resolved in all three.
 */
internal class LocalCopyStore(private val dir: File, private val pinnedDir: File, private val legacyDir: File? = null) {
    private val all get() = listOfNotNull(pinnedDir, dir, legacyDir)

    fun dirFor(pinned: Boolean): File = (if (pinned) pinnedDir else dir).also { it.mkdirs() }

    /** The existing file of [name], pinned folder first; null when it is in none. */
    fun resolve(name: String): File? = all.map { File(it, name) }.firstOrNull { it.isFile }

    /** Removes [name] from every folder. */
    fun delete(name: String) { all.forEach { File(it, name).delete() } }

    /** Whether [f] is a file of this store (the only ones a handle may name). */
    fun owns(f: File): Boolean {
        val c = f.canonicalPath
        return all.any { c.startsWith(it.canonicalPath + File.separator) }
    }

    /** Moves the copy [name] from [dir] or the legacy folder to the pinned folder; returns the file where it is now, null when there is none. */
    fun moveToPinned(name: String): File? {
        val target = File(dirFor(true), name)
        val src = listOfNotNull(dir, legacyDir).map { File(it, name) }.firstOrNull { it.isFile }
        if (target.isFile) { listOfNotNull(dir, legacyDir).forEach { File(it, name).delete() }; return target }
        if (src == null) return null
        return if (relocate(src, target)) target else src
    }

    /** One simple migration: copies of pinned items left in the cache by an older version go to the pinned folder. */
    fun migrate(pinnedNames: List<String>) { pinnedNames.forEach { runCatching { moveToPinned(it) } } }

    /**
     * One simple migration: what older versions left in the legacy (cache) folder moves to [dir], so the system can no longer
     * empty it from under the index. A partial download and the preview files stay where they are (they are cheap to make again).
     * A copy that is already in [dir] wins. Returns how many files moved.
     */
    fun migrateLegacy(): Int {
        val from = legacyDir?.takeIf { it.isDirectory } ?: return 0
        var n = 0
        from.listFiles { f -> f.isFile && !f.name.endsWith(".part") && !f.name.endsWith(".preview.pdf") }?.forEach { src ->
            val target = File(dirFor(false), src.name)
            if (target.isFile) src.delete() else if (relocate(src, target)) n++
        }
        return n
    }

    /** Rename, or copy then delete; false (and the source kept) when it could not be done. */
    private fun relocate(src: File, target: File): Boolean {
        if (src.renameTo(target)) return true
        val ok = runCatching { src.copyTo(target, overwrite = true); target.length() == src.length() }.getOrDefault(false)
        if (!ok) { target.delete(); return false }
        src.delete()
        return true
    }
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
