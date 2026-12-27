// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import android.content.Context
import java.io.File
import java.util.concurrent.atomic.AtomicInteger

/**
 * Where a scan in progress lives: photos and one small state file in the app's cache folder, so a rotation, the process being
 * killed or the person leaving for a minute does not lose the pages. [clear] removes everything (saved or discarded).
 */
internal class ScanStore(context: Context) {
    private val dir = File(context.cacheDir, "eri-files/scan2").also { it.mkdirs() }
    private val state get() = File(dir, "session.txt")

    fun newPageFile(): File = File(dir, "p-${System.currentTimeMillis()}-${counter.incrementAndGet()}.jpg")
    fun file(page: ScanPage): File = File(dir, page.file)
    fun folder(): File = dir

    /** The saved session, minus pages whose photo is gone. */
    fun load(): ScanSession {
        val text = runCatching { state.readText() }.getOrNull() ?: return ScanSession()
        val s = ScanSession.decode(text)
        return ScanSession(s.pages.filter { File(dir, it.file).length() > 0 })
    }

    fun save(s: ScanSession) {
        runCatching {
            val tmp = File(dir, "session.tmp")
            tmp.writeText(s.encode())
            if (!tmp.renameTo(state)) { state.writeText(s.encode()); tmp.delete() }
            // photos of pages that were deleted or retaken
            val keep = s.pages.map { it.file }.toSet() + setOf("session.txt", "session.tmp")
            dir.listFiles()?.filter { it.name !in keep }?.forEach { it.delete() }
        }
    }

    fun clear() { runCatching { dir.deleteRecursively(); dir.mkdirs() } }

    private companion object { val counter = AtomicInteger() }
}
