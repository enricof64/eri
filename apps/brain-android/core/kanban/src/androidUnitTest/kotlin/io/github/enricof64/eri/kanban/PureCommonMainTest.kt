// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.kanban

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/** commonMain stays free of Android and JVM-only classes (SPEC §0): that is what lets iOS share it. */
class PureCommonMainTest {
    @Test fun noPlatformImportsInCommonMain() {
        val root = File("src/commonMain/kotlin")
        assertTrue(root.isDirectory, "expected folder: ${root.absolutePath}")
        val forbidden = listOf("import android.", "import java.", "import javax.", "import okhttp3.")
        val offenders = root.walkTopDown().filter { it.extension == "kt" }.flatMap { f ->
            f.readLines().filter { line -> forbidden.any { line.trim().startsWith(it) } }.map { "${f.name}: $it" }
        }.toList()
        assertTrue(offenders.isEmpty(), "platform imports in commonMain:\n" + offenders.joinToString("\n"))
    }
}
