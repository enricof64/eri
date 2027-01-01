// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.trash

import java.io.File
import java.util.Properties

/** One thing in the app's trash. [expiresAt] and [trashedAt] are milliseconds since 1970. */
data class TrashItem(
    val id: String,
    val name: String,
    /** The absolute path it came from, where «put back» returns it. */
    val originalPath: String,
    val isFolder: Boolean,
    val size: Long,
    val trashedAt: Long,
    val expiresAt: Long,
)

/**
 * The app's own trash for local files (spec 1000.7 and owner decision 5 of 1000.10): «Move to trash» instead of delete, kept 30 days,
 * the person can put a thing back or empty the trash. It lives in the app's private storage, outside every synced folder, so moving a
 * file here never touches the server copy (decision 3: deleting on one device does not delete the server's file).
 *
 * One folder per item: `<root>/<id>/data` (the file or folder) and `<root>/<id>/meta` (a small properties file). The clock is injected
 * so the 30 days are tested without waiting.
 */
class AppTrash internal constructor(
    private val root: File,
    private val clock: () -> Long,
    private val keepDays: Int,
    private val rename: (File, File) -> Boolean,
    private val remove: (File) -> Boolean,
) {
    constructor(root: File, clock: () -> Long = System::currentTimeMillis, keepDays: Int = KEEP_DAYS) :
        this(root, clock, keepDays, File::renameTo, { if (it.isDirectory) it.deleteRecursively() else it.delete() })

    private val keepMs get() = keepDays * DAY_MS
    private var serial = 0L

    /** Moves [file] in. Returns the item, or null when the file is not there or cannot be moved. Never throws for an ordinary failure. */
    fun moveIn(file: File): TrashItem? {
        if (!file.exists() || isInside(file)) return null
        val now = clock()
        val id = "${now}-${serial++}"
        val dir = File(root, id)
        val data = File(dir, DATA)
        val folder = file.isDirectory
        val size = sizeOf(file)
        if (!dir.mkdirs()) return null
        // the description first: a process that stops between the move and this line would leave data nobody can see or restore
        val item = TrashItem(id, file.name, file.absolutePath, folder, size, now, now + keepMs)
        if (!runCatching { writeMeta(dir, item) }.getOrDefault(false)) { dir.deleteRecursively(); return null }
        if (!rename(file, data)) {
            // another volume (a card, a USB drive): copy, verify, then remove the original. The copy is never deleted once the original
            // has been touched: a removal that stops half way leaves the whole copy here and what is left of the original where it was.
            val ok = runCatching { if (folder) file.copyRecursively(data, overwrite = false) else { file.copyTo(data); true } }.getOrDefault(false)
            if (!ok || sizeOf(data) != size) { dir.deleteRecursively(); return null }
            val removed = runCatching { remove(file) }.getOrDefault(false)
            if (!removed && file.exists() && sizeOf(file) == size) { dir.deleteRecursively(); return null }
        }
        return item
    }

    /** What is in the trash, newest first. A damaged entry (no `meta`) is skipped, never shown half. */
    fun list(): List<TrashItem> =
        (root.listFiles { f -> f.isDirectory }.orEmpty()).filter { File(it, DATA).exists() }.mapNotNull { readMeta(it) }.sortedWith(compareByDescending<TrashItem> { it.trashedAt }.thenBy { it.id })

    /** Whole days left before [item] is removed for good, at least 0. */
    fun daysLeft(item: TrashItem): Int = (((item.expiresAt - clock()) + DAY_MS - 1) / DAY_MS).coerceAtLeast(0).toInt()

    /**
     * Puts [id] back where it came from. If something is there now it is NOT replaced: the restored one gets « (restored)» before its
     * extension, then «(restored 2)» and so on. Returns the file, or null when the item is unknown or could not be moved.
     */
    fun restore(id: String): File? {
        val dir = entry(id) ?: return null
        val item = readMeta(dir) ?: return null
        val data = File(dir, DATA)
        if (!data.exists()) return null
        val orig = File(item.originalPath)
        orig.parentFile?.mkdirs()
        val target = freeName(orig)
        val moved = data.renameTo(target) ||
            runCatching { if (item.isFolder) data.copyRecursively(target, overwrite = false) else { data.copyTo(target); true } }.getOrDefault(false)
        if (!moved || !target.exists()) return null
        dir.deleteRecursively()
        return target
    }

    /** Removes [id] for good. */
    fun deleteForever(id: String): Boolean = entry(id)?.deleteRecursively() ?: false

    /** Removes what has been in the trash [keepDays] days or more. Run when the app starts and when the trash is opened. Returns how many. */
    fun purgeExpired(): Int {
        val now = clock()
        var n = 0
        for (it in list()) if (now >= it.expiresAt && deleteForever(it.id)) n++
        // an entry with no data is an empty shell (a move that never happened): it goes once old enough to not be a move in progress.
        // One that holds data but has no readable `meta` is KEPT: the bytes are the person's, and deleting them for a missing note is the worse mistake.
        for (d in root.listFiles { f -> f.isDirectory }.orEmpty()) {
            if (!File(d, DATA).exists() && now - d.lastModified() > DAY_MS) { d.deleteRecursively(); n++ }
        }
        return n
    }

    /** Empties the trash. Returns how many items went. */
    fun empty(): Int = list().count { deleteForever(it.id) }

    private fun entry(id: String): File? =
        if (id.isNotEmpty() && id.all { it.isDigit() || it == '-' }) File(root, id).takeIf { it.isDirectory } else null

    /** Never trash the trash itself (a path that is, or contains, the trash folder). */
    private fun isInside(file: File): Boolean {
        val r = runCatching { root.canonicalFile }.getOrDefault(root.absoluteFile)
        val f = runCatching { file.canonicalFile }.getOrDefault(file.absoluteFile)
        return f == r || f.path.startsWith(r.path + File.separator) || r.path.startsWith(f.path + File.separator)
    }

    private fun freeName(orig: File): File {
        if (!orig.exists()) return orig
        val dot = orig.name.lastIndexOf('.').takeIf { it > 0 } ?: orig.name.length
        val stem = orig.name.substring(0, dot)
        val ext = orig.name.substring(dot)
        var n = 1
        while (true) {
            val tag = if (n == 1) " (restored)" else " (restored $n)"
            val c = File(orig.parentFile, stem + tag + ext)
            if (!c.exists()) return c
            n++
        }
    }

    private fun sizeOf(f: File): Long = if (f.isDirectory) f.walkTopDown().filter { it.isFile }.sumOf { it.length() } else f.length()

    private fun writeMeta(dir: File, i: TrashItem): Boolean {
        val p = Properties()
        p["name"] = i.name
        p["path"] = i.originalPath
        p["folder"] = i.isFolder.toString()
        p["size"] = i.size.toString()
        p["at"] = i.trashedAt.toString()
        p["until"] = i.expiresAt.toString()
        File(dir, META).outputStream().use { p.store(it, null) }
        return true
    }

    private fun readMeta(dir: File): TrashItem? = runCatching {
        val p = Properties().also { pr -> File(dir, META).inputStream().use { pr.load(it) } }
        TrashItem(
            dir.name, p.getProperty("name"), p.getProperty("path"), p.getProperty("folder") == "true",
            p.getProperty("size").toLong(), p.getProperty("at").toLong(), p.getProperty("until").toLong(),
        )
    }.getOrNull()

    companion object {
        const val KEEP_DAYS = 30
        private const val DAY_MS = 24L * 60 * 60 * 1000
        private const val DATA = "data"
        private const val META = "meta"
    }
}
