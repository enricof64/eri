// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * commonMain deve restare senza Android e senza classi solo-JVM (SPEC §0): è la
 * condizione perché iOS arrivi dopo senza riscrivere. Gira solo sulla JVM
 * (androidUnitTest) perché deve leggere i file sorgente. Qui androidx.compose e androidx.lifecycle sono multipiattaforma e restano ammessi.
 */
class PureCommonMainTest {
    @Test fun noPlatformImportsInCommonMain() {
        val root = File("src/commonMain/kotlin")
        assertTrue(root.isDirectory, "cartella attesa: ${root.absolutePath}")
        val forbidden = listOf("import android.", "import java.", "import javax.", "import okhttp3.")
        val offenders = root.walkTopDown().filter { it.extension == "kt" }.flatMap { f ->
            f.readLines().filter { line -> forbidden.any { line.trim().startsWith(it) } }.map { "${f.name}: $it" }
        }.toList()
        assertTrue(offenders.isEmpty(), "import di piattaforma in commonMain:\n" + offenders.joinToString("\n"))
    }
}
