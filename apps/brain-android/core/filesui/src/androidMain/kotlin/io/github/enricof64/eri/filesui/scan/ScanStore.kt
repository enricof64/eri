// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import android.content.Context
import java.io.File
import java.util.concurrent.atomic.AtomicInteger

/**
 * Where a scan in progress lives: photos and one small state file in the app's cache folder, so a rotation, the process being
 * killed or the person leaving for a minute does not lose the pages. [clear] removes everything (saved or discarded).
 */
internal class ScanStore(private val dir: File) {
    constructor(context: Context) : this(File(context.cacheDir, "eri-files/scan2"))

    init { dir.mkdirs() }
    private var lastVersion = -1L
    private val state get() = File(dir, "session.txt")

    fun newPageFile(): File = File(dir, "p-${System.currentTimeMillis()}-${counter.incrementAndGet()}.jpg")
    fun file(page: ScanPage): File = File(dir, page.file)
    fun folder(): File = dir

    /**
     * The saved session, minus pages whose photo is gone. With [sweep] it also deletes photos that belong to no page (left by a scan that
     * was killed half way); only do that when the scanner is OPENED, never while photos may still be arriving.
     */
    fun load(sweep: Boolean = false): ScanSession {
        val text = runCatching { state.readText() }.getOrNull()
        val s = if (text == null) ScanSession() else ScanSession.decode(text)
        val alive = ScanSession(s.pages.filter { File(dir, it.file).length() > 0 })
        if (sweep) {
            val keep = alive.pages.map { it.file }.toSet() + setOf("session.txt", "session.tmp")
            dir.listFiles()?.filter { it.name !in keep }?.forEach { it.delete() }
        }
        return alive
    }

    /** Writes the state file. [version] grows with every edit: a save that arrives late with an older version is dropped. Never deletes photos. */
    @Synchronized
    fun save(s: ScanSession, version: Long) {
        if (version < lastVersion) return
        lastVersion = version
        runCatching {
            dir.mkdirs()
            val tmp = File(dir, "session.tmp")
            tmp.writeText(s.encode())
            if (!tmp.renameTo(state)) { state.writeText(s.encode()); tmp.delete() }
        }
    }

    @Synchronized
    fun clear() { runCatching { dir.deleteRecursively(); dir.mkdirs() }; lastVersion = -1L }

    private companion object { val counter = AtomicInteger() }
}
