// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.ops

/**
 * What the app does with a file before it sends or opens it (spec 1000.7): the size limit, and what the BYTES are, not what the name
 * says. A program or a script is never opened from this app, so it is never run or installed by it; it can still be moved, shared and
 * uploaded (the server has its own antivirus stage). Nothing here executes anything. Pure, tested on the JVM.
 */
object IncomingScan {
    /** The most one file may weigh to be queued from this app: 4 GiB. The server states its own limit and refuses above it too. */
    const val MAX_BYTES = 4L * 1024 * 1024 * 1024

    /** How many bytes of the head are enough to tell the kinds below. */
    const val HEAD = 16

    enum class Kind {
        /** Anything else: documents, pictures, archives... */
        PLAIN,
        /** An Android package (`.apk`, `.apks`, `.xapk`) or a ZIP that calls itself one. */
        ANDROID_PACKAGE,
        /** A native program (ELF, Windows PE, Mach-O) or a Dalvik file. */
        PROGRAM,
        /** Text that starts with `#!`, or a name that is a script (`.sh`, `.bat`, `.cmd`, `.ps1`, `.vbs`, `.js`...). */
        SCRIPT,
    }

    private val scriptExt = setOf("sh", "bash", "zsh", "bat", "cmd", "ps1", "vbs", "js", "jse", "wsf", "py", "pl", "rb", "command", "jar")
    private val packageExt = setOf("apk", "apks", "xapk", "apkm")

    /** The kind of the file called [name] whose first bytes are [head]. The bytes win over the name; a dangerous name is dangerous whatever the bytes. */
    fun kind(name: String, head: ByteArray): Kind {
        val ext = name.substringAfterLast('.', "").lowercase()
        fun starts(vararg b: Int) = head.size >= b.size && b.indices.all { (head[it].toInt() and 0xFF) == b[it] }
        return when {
            starts(0x7F, 0x45, 0x4C, 0x46) -> Kind.PROGRAM                       // ELF
            starts(0x4D, 0x5A) -> Kind.PROGRAM                                    // MZ: Windows PE
            starts(0xCF, 0xFA, 0xED, 0xFE) || starts(0xCE, 0xFA, 0xED, 0xFE) || starts(0xCA, 0xFE, 0xBA, 0xBE) -> Kind.PROGRAM // Mach-O, fat/java class
            starts(0x64, 0x65, 0x78, 0x0A) -> Kind.PROGRAM                        // dex\n
            starts(0x23, 0x21) -> Kind.SCRIPT                                     // #!
            ext in packageExt -> Kind.ANDROID_PACKAGE
            ext in scriptExt -> Kind.SCRIPT
            else -> Kind.PLAIN
        }
    }

    /** Whether the app may hand the file to a viewer. A program, a script and an Android package are never opened from here. */
    fun mayOpen(name: String, head: ByteArray): Boolean = kind(name, head) == Kind.PLAIN

    sealed interface Verdict {
        data object Ok : Verdict
        data object TooLarge : Verdict
        /** Queued and sent like any file, but never opened here. */
        data class Careful(val kind: Kind) : Verdict
    }

    fun check(name: String, size: Long, head: ByteArray): Verdict = when {
        size > MAX_BYTES -> Verdict.TooLarge
        else -> kind(name, head).let { if (it == Kind.PLAIN) Verdict.Ok else Verdict.Careful(it) }
    }
}
