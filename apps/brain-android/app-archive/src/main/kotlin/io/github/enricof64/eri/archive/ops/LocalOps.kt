// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.ops

import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.LinkOption

/**
 * File operations on the phone's own storage (spec 1000, slice A3): copy, move, rename, with the rules that keep them safe. Nothing
 * here replaces or overwrites: a taken name gets a number (`report (2).pdf`). A folder never goes into itself. Delete is NOT here:
 * the person's delete is the app's trash (`AppTrash`), never a hard delete (spec 1000.7).
 *
 * Pure `java.io`, tested on the JVM against a temporary directory.
 */
object LocalOps {
    enum class Why { NOT_FOUND, EXISTS, INTO_ITSELF, PROTECTED, BAD_NAME, DENIED, NO_SPACE, OTHER }

    sealed interface Result {
        data class Done(val file: File) : Result
        /** The copy at [file] is whole and kept, but the original could not be removed completely: what is left of it stays. Recoverable, nothing is lost. */
        data class Partial(val file: File) : Result
        data class Failed(val why: Why) : Result
    }

    /** `null` when [name] can be a file name here: not blank, no slash or NUL, not `.` or `..`, at most 255 bytes. */
    fun checkName(name: String): Why? = when {
        name.isBlank() || name == "." || name == ".." -> Why.BAD_NAME
        '/' in name || '\u0000' in name -> Why.BAD_NAME
        name.toByteArray(Charsets.UTF_8).size > 255 -> Why.BAD_NAME
        else -> null
    }

    /** [name] if it is free in [dir], else `stem (2).ext`, `stem (3).ext`... The extension stays last (`a.tar.gz` becomes `a.tar (2).gz`). */
    fun uniqueName(dir: File, name: String): String {
        if (!File(dir, name).exists()) return name
        val dot = name.lastIndexOf('.').takeIf { it > 0 } ?: name.length
        val stem = name.substring(0, dot)
        val ext = name.substring(dot)
        var n = 2
        while (true) {
            val c = "$stem ($n)$ext"
            if (!File(dir, c).exists()) return c
            n++
        }
    }

    /**
     * `Android/data` and `Android/obb` at the top of a volume, and everything below: the system keeps other apps' files there and gives
     * no access (spec 1000.3). The screen says «Protected by Android» and offers no action.
     */
    fun isProtected(volumeRoot: File, f: File): Boolean {
        val root = runCatching { volumeRoot.canonicalFile }.getOrDefault(volumeRoot.absoluteFile)
        val file = runCatching { f.canonicalFile }.getOrDefault(f.absoluteFile)
        val rel = file.path.removePrefix(root.path).trimStart(File.separatorChar).split(File.separatorChar)
        return rel.size >= 2 && rel[0].equals("Android", ignoreCase = true) && (rel[1].equals("data", ignoreCase = true) || rel[1].equals("obb", ignoreCase = true))
    }

    private fun inside(child: File, parent: File): Boolean {
        val c = runCatching { child.canonicalFile }.getOrDefault(child.absoluteFile)
        val p = runCatching { parent.canonicalFile }.getOrDefault(parent.absoluteFile)
        return c == p || c.path.startsWith(p.path + File.separator)
    }

    private fun isLink(f: File) = Files.isSymbolicLink(f.toPath())

    /** Copies [src] (a file, or a folder with everything in it) into the folder [destDir] under a free name. A link is skipped, never followed. */
    fun copy(src: File, destDir: File): Result {
        if (!src.exists()) return Result.Failed(Why.NOT_FOUND)
        if (!destDir.isDirectory) return Result.Failed(Why.NOT_FOUND)
        if (src.isDirectory && inside(destDir, src)) return Result.Failed(Why.INTO_ITSELF)
        val target = File(destDir, uniqueName(destDir, src.name))
        return try {
            copyTree(src, target)
            if (sizeOf(target) != sizeOf(src)) { target.deleteRecursively(); Result.Failed(Why.OTHER) } else Result.Done(target)
        } catch (e: IOException) {
            target.deleteRecursively()
            Result.Failed(classify(e))
        } catch (e: SecurityException) {
            target.deleteRecursively()
            Result.Failed(Why.DENIED)
        }
    }

    private fun copyTree(src: File, target: File) {
        if (isLink(src)) return
        if (src.isDirectory) {
            if (!target.mkdirs() && !target.isDirectory) throw IOException("cannot create folder")
            for (c in src.listFiles() ?: throw IOException("cannot read folder")) copyTree(c, File(target, c.name))
        } else {
            src.copyTo(target, overwrite = false)
            target.setLastModified(src.lastModified())
        }
    }

    /**
     * Moves [src] into [destDir]. The same folder is a no-op. On the same volume it is a rename; across volumes it is a copy, and the
     * original is removed only when the copy is whole.
     */
    fun move(src: File, destDir: File): Result = move(src, destDir, File::renameTo, ::removeTree)

    /**
     * [move] with the rename and the removal of the original injectable (tests force the cross-volume path and a removal that fails
     * half way). Rule: the copy is verified whole BEFORE the original is touched, and once the original has been touched the copy is
     * never deleted. If the removal fails while the original is still whole, the copy is dropped (one coherent copy, the original); if
     * it fails after some of the original is gone, the copy stays and the result is [Result.Partial]. Never zero copies.
     */
    internal fun move(src: File, destDir: File, rename: (File, File) -> Boolean, remove: (File) -> Boolean): Result {
        if (!src.exists()) return Result.Failed(Why.NOT_FOUND)
        if (!destDir.isDirectory) return Result.Failed(Why.NOT_FOUND)
        if (src.isDirectory && inside(destDir, src)) return Result.Failed(Why.INTO_ITSELF)
        if (runCatching { src.canonicalFile.parentFile == destDir.canonicalFile }.getOrDefault(false)) return Result.Done(src)
        val target = File(destDir, uniqueName(destDir, src.name))
        if (rename(src, target)) return Result.Done(target)
        val copied = copy(src, destDir)
        if (copied !is Result.Done) return copied
        val expected = sizeOf(copied.file)
        val removed = runCatching { remove(src) }.getOrDefault(false)
        if (removed || !src.exists()) return copied
        // the original may be part gone now: only a still-whole original lets the copy go
        if (sizeOf(src) == expected) { copied.file.deleteRecursively(); return Result.Failed(Why.DENIED) }
        return Result.Partial(copied.file)
    }

    private fun removeTree(f: File): Boolean = if (f.isDirectory) f.deleteRecursively() else f.delete()

    /** Renames [f] inside its folder. A name that is taken is refused, never replaced; a change of case only is allowed. */
    fun rename(f: File, newName: String): Result {
        checkName(newName)?.let { return Result.Failed(it) }
        if (!f.exists()) return Result.Failed(Why.NOT_FOUND)
        val parent = f.parentFile ?: return Result.Failed(Why.DENIED)
        val target = File(parent, newName)
        val sameFile = runCatching { target.exists() && target.canonicalFile == f.canonicalFile }.getOrDefault(false)
        if (target.exists() && !sameFile) return Result.Failed(Why.EXISTS)
        return if (f.renameTo(target)) Result.Done(target) else Result.Failed(Why.DENIED)
    }

    /** A new folder in [dir]. A name that is taken is refused. */
    fun newFolder(dir: File, name: String): Result {
        checkName(name)?.let { return Result.Failed(it) }
        if (!dir.isDirectory) return Result.Failed(Why.NOT_FOUND)
        val target = File(dir, name)
        if (target.exists()) return Result.Failed(Why.EXISTS)
        return if (target.mkdir()) Result.Done(target) else Result.Failed(Why.DENIED)
    }

    private fun classify(e: IOException): Why {
        val m = e.message.orEmpty()
        return when {
            m.contains("No space", ignoreCase = true) || m.contains("ENOSPC") -> Why.NO_SPACE
            m.contains("Permission denied", ignoreCase = true) || m.contains("EACCES") || m.contains("Read-only", ignoreCase = true) -> Why.DENIED
            else -> Why.OTHER
        }
    }

    private fun sizeOf(f: File): Long = when {
        isLink(f) -> 0
        f.isDirectory -> (f.listFiles() ?: emptyArray()).sumOf { sizeOf(it) }
        else -> runCatching { Files.size(f.toPath()) }.getOrDefault(f.length())
    }
}
