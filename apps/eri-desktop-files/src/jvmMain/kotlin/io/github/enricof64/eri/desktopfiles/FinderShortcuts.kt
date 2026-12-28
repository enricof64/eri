// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.util.concurrent.TimeUnit

/**
 * A Desktop shortcut to a synced folder: a Finder ALIAS (it follows the folder if it is renamed or moved, and has the folder's icon),
 * made by asking Finder through AppleScript. The first time the system asks the person to let the app control Finder (Automation);
 * a refusal is an ordinary failure, never retried behind their back. There is no supported way to add a folder to the sidebar from an
 * app, so that part is a hint in the screen (drag the folder to the sidebar). [run] is injected so a test never starts `osascript`.
 */
class FinderShortcuts(
    private val desktop: File = File(System.getProperty("user.home"), "Desktop"),
    private val run: (List<String>) -> Boolean = ::runOsascript,
) {
    /** The name of the alias: the folder's name, and a number after it when that name is taken (never an overwrite). */
    fun aliasName(folder: File): String {
        val base = folder.name.filter { it != '/' && it != ':' && it.code >= 32 }.trim().ifEmpty { "ERI Files" }
        if (!File(desktop, base).exists()) return base
        var n = 2
        while (File(desktop, "$base $n").exists()) n++
        return "$base $n"
    }

    /** The AppleScript: paths travel as arguments (`on run argv`), never spliced into the script text. */
    fun command(folder: File, name: String): List<String> = listOf(
        "osascript",
        "-e", "on run argv",
        "-e", "tell application \"Finder\"",
        "-e", "set a to make new alias file to (POSIX file (item 1 of argv) as alias) at (POSIX file (item 2 of argv) as alias)",
        "-e", "set name of a to (item 3 of argv)",
        "-e", "end tell",
        "-e", "end run",
        folder.canonicalPath, desktop.path, name,
    )

    fun createOnDesktop(folder: File): Result<String> = runCatching {
        require(folder.isDirectory) { "the folder does not exist" }
        require(desktop.isDirectory) { "there is no Desktop folder" }
        val name = aliasName(folder)
        check(run(command(folder, name))) { "Finder did not make the alias" }
        name
    }
}

private fun runOsascript(cmd: List<String>): Boolean = runCatching {
    val p = ProcessBuilder(cmd).redirectErrorStream(true).start()
    p.inputStream.readAllBytes()
    p.waitFor(20, TimeUnit.SECONDS) && p.exitValue() == 0
}.getOrDefault(false)
