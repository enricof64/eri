// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Guard: the Chat and Brain surfaces never use the static, dark-theme accent colours (`BrainColors.Amber/Aqua/Lilac/Rose`
 * and their containers) directly. On a light surface they measure well under 3:1 as text or icons. Read the theme token
 * instead (`BrainTheme.colors.amber` ...): it has a darker light-theme value that clears 4.5:1, and an accent carries state
 * only (a status, a warning), never plain information. The design system itself owns the static values.
 * Reads the sources, so it is JVM-only; the Gradle test working directory is the `androidApp` module.
 */
class NoStaticAccentColoursTest {
    private val modules = listOf("androidApp", "app-chat", "core/chatui", "core/brainshell", "core/today", "core/wiki", "core/onboarding", "core/tasks", "core/notes", "app-tasks", "app-notes")
    private val accent = Regex("""BrainColors\.(Amber|Aqua|Lilac|Rose)(Container|Deep)?\b""")

    @Test fun chatAndBrainReadAccentsFromTheTheme() {
        val root = File("..")
        val offenders = mutableListOf<String>()
        for (m in modules) {
            val dir = File(root, m)
            if (!dir.isDirectory) continue
            dir.walkTopDown()
                .onEnter { it.name != "build" && it.name != "test" && it.name != "androidUnitTest" && it.name != "commonTest" }
                .filter { it.extension == "kt" && "src" in it.path.split(File.separatorChar) }
                .forEach { f ->
                    f.readLines().forEachIndexed { i, line ->
                        if (line.trim().startsWith("//") || line.trim().startsWith("*")) return@forEachIndexed
                        if (accent.containsMatchIn(line)) offenders += "${f.relativeTo(root).path}:${i + 1}"
                    }
                }
        }
        assertTrue(offenders.isEmpty(), "Static accent colour used outside the design system; use BrainTheme.colors.<accent>:\n" + offenders.joinToString("\n"))
    }
}
