// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class FinderShortcutsTest {
    private fun tmp(): File = Files.createTempDirectory("eri-finder-shortcuts").toFile()

    @Test
    fun theAliasNameIsTheFoldersNameAndNeverOverwrites() {
        val d = tmp(); val desktop = File(d, "Desktop").apply { mkdirs() }; val folder = File(d, "Recipes").apply { mkdirs() }
        val s = FinderShortcuts(desktop) { true }
        assertEquals("Recipes", s.aliasName(folder))
        File(desktop, "Recipes").writeText("x"); File(desktop, "Recipes 2").writeText("x")
        assertEquals("Recipes 3", s.aliasName(folder))
        d.deleteRecursively()
    }

    @Test
    fun pathsTravelAsArgumentsNeverInsideTheScript() {
        val d = tmp(); val desktop = File(d, "Desktop").apply { mkdirs() }; val folder = File(d, "a\"b' c").apply { mkdirs() }
        var seen: List<String>? = null
        val r = FinderShortcuts(desktop) { seen = it; true }.createOnDesktop(folder)
        assertTrue(r.isSuccess)
        val cmd = seen!!
        val script = cmd.filterIndexed { i, _ -> i > 0 && cmd[i - 1] == "-e" }.joinToString("\n")
        assertFalse("a\"b" in script || desktop.path in script, "no path inside the script text")
        assertEquals(listOf(folder.canonicalPath, desktop.path, r.getOrThrow()), cmd.takeLast(3))
        d.deleteRecursively()
    }

    @Test
    fun aRefusedAutomationOrAMissingFolderIsAFailureNotACrash() {
        val d = tmp(); val desktop = File(d, "Desktop").apply { mkdirs() }; val folder = File(d, "F").apply { mkdirs() }
        assertTrue(FinderShortcuts(desktop) { false }.createOnDesktop(folder).isFailure)
        assertTrue(FinderShortcuts(desktop) { true }.createOnDesktop(File(d, "missing")).isFailure)
        assertTrue(FinderShortcuts(File(d, "nodesktop")) { true }.createOnDesktop(folder).isFailure)
        d.deleteRecursively()
    }
}
