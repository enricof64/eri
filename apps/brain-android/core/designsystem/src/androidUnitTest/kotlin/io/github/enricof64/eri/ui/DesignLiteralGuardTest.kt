// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Ratchet against raw shape and font-size literals outside :core:designsystem: screens use the roles of `BrainType`
 * and the tokens of `Radii`.
 *
 * The committed baseline `core/designsystem/ui-literals-baseline.txt` holds the number of literals per file (`path=count`).
 * The test fails when a file not in the baseline has a literal, or when a file's count grows. Counts may only shrink:
 * after removing literals, lower the numbers with `UI_LITERALS_UPDATE=1 ./gradlew :core:designsystem:testDebugUnitTest
 * --tests '*DesignLiteralGuardTest'` (update mode refuses to write a baseline that grows anywhere).
 * A line that must keep a literal on purpose carries a `// literal-ok` comment and is not counted.
 * The summary is also written to `build/reports/ui-literals.txt`.
 */
class DesignLiteralGuardTest {
    private val shape = Regex("""RoundedCornerShape\(\s*[0-9]""")
    private val font = Regex("""fontSize\s*=\s*[0-9]""")

    private fun count(appsRoot: File): Map<String, Int> {
        val ownModule = File(appsRoot, "core/designsystem").canonicalPath
        val perFile = sortedMapOf<String, Int>()
        appsRoot.walkTopDown()
            .onEnter { d -> d.name != "build" && d.name != ".gradle" && d.name != "node_modules" }
            .filter { it.extension == "kt" }
            .filter { !it.canonicalPath.startsWith(ownModule) }
            .filter { f -> val p = f.path.replace('\\', '/'); "/src/" in p && !Regex("/src/[A-Za-z]*[Tt]est[A-Za-z]*/").containsMatchIn(p) }
            .forEach { f ->
                val n = f.readLines().count { line ->
                    val t = line.trimStart()
                    !(t.startsWith("//") || t.startsWith("*") || t.startsWith("/*")) && "literal-ok" !in line &&
                        (shape.containsMatchIn(line) || font.containsMatchIn(line))
                }
                if (n > 0) perFile[f.relativeTo(appsRoot).path.replace('\\', '/')] = n
            }
        return perFile
    }

    private fun readBaseline(f: File): Map<String, Int> =
        if (!f.isFile) emptyMap()
        else f.readLines().map { it.trim() }.filter { it.isNotEmpty() && !it.startsWith("#") }
            .associate { it.substringBeforeLast('=') to it.substringAfterLast('=').toInt() }.toSortedMap()

    @Test fun literalsOutsideTheDesignSystem() {
        val appsRoot = File("../..").canonicalFile
        assertTrue(File(appsRoot, "core/designsystem").isDirectory, "expected the apps root at ${appsRoot.path}")
        val baselineFile = File(appsRoot, "core/designsystem/ui-literals-baseline.txt")
        val current = count(appsRoot)
        val baseline = readBaseline(baselineFile)

        val grown = current.filter { (f, n) -> n > (baseline[f] ?: 0) }
        val shrunk = baseline.filter { (f, n) -> (current[f] ?: 0) < n }

        val perModule = current.entries.groupingBy { it.key.substringBefore("/src/") }.fold(0) { a, e -> a + e.value }.toSortedMap()
        val summary = "UI literal ratchet: ${current.values.sum()} shape/font-size literals outside :core:designsystem (baseline ${baseline.values.sum()})\n" +
            perModule.entries.joinToString("\n") { "  ${it.key}: ${it.value}" }
        println(summary)
        File("build/reports").apply { mkdirs() }.let {
            File(it, "ui-literals.txt").writeText(summary + "\n\n" + current.entries.joinToString("\n") { e -> "${e.key}=${e.value}" } + "\n")
        }

        if (System.getenv("UI_LITERALS_UPDATE") == "1") {
            assertTrue(grown.isEmpty() || !baselineFile.isFile, "refusing to write a baseline that grows:\n" + grown.entries.joinToString("\n") { "${it.key}: ${baseline[it.key] ?: 0} -> ${it.value}" })
            baselineFile.writeText(
                "# Raw RoundedCornerShape(N) / fontSize = N literals per file outside :core:designsystem. This list may only shrink.\n" +
                    "# Use BrainType roles and Radii tokens instead; a deliberate exception carries a '// literal-ok' comment on its line.\n" +
                    "# Regenerate after removing literals: UI_LITERALS_UPDATE=1 (see DesignLiteralGuardTest).\n" +
                    current.entries.joinToString("\n") { "${it.key}=${it.value}" } + "\n",
            )
            return
        }
        assertTrue(
            grown.isEmpty(),
            "New raw shape/font-size literals (use BrainType roles / Radii tokens, or mark the line // literal-ok):\n" +
                grown.entries.joinToString("\n") { "  ${it.key}: ${baseline[it.key] ?: 0} -> ${it.value}" },
        )
        if (shrunk.isNotEmpty()) println("Baseline can be lowered for ${shrunk.size} file(s); run with UI_LITERALS_UPDATE=1.")
    }
}
