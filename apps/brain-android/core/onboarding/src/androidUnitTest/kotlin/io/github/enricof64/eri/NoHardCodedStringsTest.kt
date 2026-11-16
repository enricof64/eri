package io.github.enricof64.eri

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Every user-visible string of :core:onboarding lives in composeResources (en + it). This fails
 * when a literal that reads like a sentence ("two words" or an accented letter) reappears in the
 * UI code. A deliberate exception goes on the same line as `// i18n-ok: <reason>`.
 */
class NoHardCodedStringsTest {
    private val root = File("src") // the Gradle test working directory is the module
    private val literal = Regex(""""((?:[^"\\]|\\.)*)"""")
    private val sentence = Regex("""[A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u00FF]{2,} +[A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u00FF]{2,}|[\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u00FF]""")

    private fun uiFiles(): List<File> =
        listOf("commonMain", "iosMain", "androidMain").map { File(root, "$it/kotlin") }
            .filter { it.exists() }.flatMap { it.walkTopDown().filter { f -> f.extension == "kt" }.toList() }
            .filter { it.path.contains("/ui/") || it.name == "OnboardingViewModel.kt" }

    @Test fun noSentenceLiteralInTheUiCode() {
        val files = uiFiles()
        assertTrue(files.isNotEmpty(), "found no source files from ${File(".").absolutePath}")
        val offenders = files.flatMap { f ->
            f.readLines().mapIndexedNotNull { i, line ->
                val t = line.trim()
                if (t.startsWith("//") || t.startsWith("*") || t.startsWith("/*") || t.startsWith("import ")) return@mapIndexedNotNull null
                if ("i18n-ok" in line || "Log." in line || "error(" in line || "require(" in line) return@mapIndexedNotNull null
                val code = line.substringBefore(" // ")
                val hit = literal.findAll(code).any { sentence.containsMatchIn(it.groupValues[1]) }
                if (hit) "${f.name}:${i + 1}: $t" else null
            }
        }
        assertTrue(offenders.isEmpty(), "Hard-coded user-visible text (move it to composeResources en/it):\n" + offenders.joinToString("\n"))
    }
}
