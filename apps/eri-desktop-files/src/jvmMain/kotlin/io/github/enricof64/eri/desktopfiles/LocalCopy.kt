// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import io.github.enricof64.eri.files.FilesError
import java.io.File
import java.util.concurrent.ConcurrentHashMap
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
    throw FilesError.Other("local_copy", 0, "cannot finish the local copy")
}
