// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Every user-visible string of ERI Brain belongs in `res/values/strings*.xml` (English) or, once moved (SPEC 520), in the Compose resources of core:today / core:brainshell, and
 * `res/values-it/` (Italian). This is a RATCHET: `src/test/resources/i18n-baseline.txt` lists the
 * `path:literal` offenders that are not migrated yet. The test fails
 *  - on a sentence-like literal ("two words" or an accented letter) in `src/main/kotlin` that is not in the baseline;
 *  - on a baseline entry that no longer exists (delete the line: the baseline only shrinks).
 * A deliberate exception goes on the same line as `// i18n-ok: <reason>` (log text, identifiers, protocol strings).
 */
class NoHardCodedStringsTest {
    private val src = File("src/main/kotlin") // the Gradle test working directory is the module
    private val baselineFile = File("src/test/resources/i18n-baseline.txt")
    private val literal = Regex(""""((?:[^"\\]|\\.)*)"""")
    private val sentence = Regex("""[A-Za-zÀ-ÖØ-öø-ÿ]{2,} +[A-Za-zÀ-ÖØ-öø-ÿ]{2,}|[À-ÖØ-öø-ÿ]""")

    private fun offenders(): Set<String> {
        val files = src.walkTopDown().filter { it.extension == "kt" }.toList()
        assertTrue(files.isNotEmpty(), "found no source files from ${File(".").absolutePath}")
        val out = sortedSetOf<String>()
        for (f in files) {
            val rel = f.relativeTo(src).path.replace(File.separatorChar, '/')
            for (line in f.readLines()) {
                val t = line.trim()
                if (t.startsWith("//") || t.startsWith("*") || t.startsWith("/*") || t.startsWith("import ")) continue
                if ("i18n-ok" in line || "Log." in line || "error(" in line || "require(" in line) continue
                val code = line.substringBefore(" // ")
                literal.findAll(code).map { it.groupValues[1] }.filter { sentence.containsMatchIn(it) }
                    .forEach { out += "$rel:$it" }
            }
        }
        return out
    }

    private fun baseline(): Set<String> =
        baselineFile.readLines().filter { it.isNotBlank() && !it.startsWith("#") }.toSet()

    @Test fun noNewSentenceLiteralInTheUiCode() {
        val fresh = offenders() - baseline()
        assertTrue(
            fresh.isEmpty(),
            "Hard-coded user-visible text: move it to res/values (en) + res/values-it, or mark the line `// i18n-ok: reason`:\n" + fresh.joinToString("\n"),
        )
    }

    @Test fun baselineOnlyShrinks() {
        val stale = baseline() - offenders()
        assertTrue(stale.isEmpty(), "Migrated: delete these lines from src/test/resources/i18n-baseline.txt:\n" + stale.joinToString("\n"))
    }
}
