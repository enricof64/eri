// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * commonMain must stay free of Android and JVM-only classes (SPEC §0): it is what lets iOS use it without rewrites.
 * Runs on the JVM (androidUnitTest) because it reads the source files; the compiler of the iOS targets is the real
 * judge, and it cannot run on Linux.
 */
class PureCommonMainTest {
    @Test fun noPlatformImportsInCommonMain() {
        val root = File("src/commonMain/kotlin")
        assertTrue(root.isDirectory, "folder expected: ${root.absolutePath}")
        val forbidden = listOf("import android.", "import java.", "import javax.", "import okhttp3.", "import androidx.work", "import androidx.activity")
        val offenders = root.walkTopDown().filter { it.extension == "kt" }.flatMap { f ->
            f.readLines().filter { line -> forbidden.any { line.trim().startsWith(it) } }.map { "${f.name}: ${it.trim()}" }
        }.toList()
        assertTrue(offenders.isEmpty(), "platform imports in commonMain:\n" + offenders.joinToString("\n"))
        // fully qualified JVM-only calls that no import line shows
        val sneaky = listOf("System.currentTimeMillis", "java.util", "java.time", "String.format(", "\"%0", ".format(")
        val hits = root.walkTopDown().filter { it.extension == "kt" }.flatMap { f ->
            f.readLines().filter { line -> !line.trim().startsWith("*") && !line.trim().startsWith("//") && sneaky.any { it in line } }.map { "${f.name}: ${it.trim()}" }
        }.toList()
        assertTrue(hits.isEmpty(), "JVM-only calls in commonMain:\n" + hits.joinToString("\n"))
    }
}
