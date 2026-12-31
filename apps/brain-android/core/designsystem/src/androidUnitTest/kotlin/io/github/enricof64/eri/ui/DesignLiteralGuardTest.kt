// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Guard against raw shape and font-size literals outside :core:designsystem: screens use the roles of
 * `BrainType` and the tokens of `Radii`.
 *
 * Currently in WARN mode: it counts the existing literals per module, prints a summary and writes
 * `build/reports/ui-literals.txt`, but does not fail. Flip [STRICT] to `true` once the apps have moved
 * to the tokens; from then on any literal fails the build.
 */
class DesignLiteralGuardTest {
    private val shape = Regex("""RoundedCornerShape\(\s*[0-9]""")
    private val font = Regex("""fontSize\s*=\s*[0-9]""")

    @Test fun literalsOutsideTheDesignSystem() {
        val appsRoot = File("../..").canonicalFile
        assertTrue(File(appsRoot, "core/designsystem").isDirectory, "expected the apps root at ${appsRoot.path}")
        val ownModule = File(appsRoot, "core/designsystem").canonicalPath
        val hits = mutableListOf<String>()
        appsRoot.walkTopDown()
            .onEnter { d -> d.name != "build" && d.name != ".gradle" && d.name != "node_modules" }
            .filter { it.extension == "kt" }
            .filter { !it.canonicalPath.startsWith(ownModule) }
            .filter { f -> val p = f.path.replace('\\', '/'); "/src/" in p && !Regex("/src/[A-Za-z]*[Tt]est[A-Za-z]*/").containsMatchIn(p) }
            .forEach { f ->
                f.readLines().forEachIndexed { i, line ->
                    val t = line.trimStart()
                    if (t.startsWith("//") || t.startsWith("*") || t.startsWith("/*")) return@forEachIndexed
                    if (shape.containsMatchIn(line) || font.containsMatchIn(line)) {
                        hits += "${f.relativeTo(appsRoot).path.replace('\\', '/')}:${i + 1}"
                    }
                }
            }
        val perModule = hits.groupingBy { it.substringBefore("/src/") }.eachCount().toSortedMap()
        val summary = "UI literal guard (warn mode): ${hits.size} shape/font-size literals outside :core:designsystem\n" +
            perModule.entries.joinToString("\n") { "  ${it.key}: ${it.value}" }
        println(summary)
        File("build/reports").apply { mkdirs() }.let { File(it, "ui-literals.txt").writeText(summary + "\n\n" + hits.joinToString("\n") + "\n") }
        if (STRICT) assertTrue(hits.isEmpty(), summary + "\n" + hits.take(50).joinToString("\n"))
    }

    private companion object {
        const val STRICT = false
    }
}
