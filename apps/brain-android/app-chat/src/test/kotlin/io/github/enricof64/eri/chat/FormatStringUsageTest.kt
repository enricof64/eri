// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/** A string with a `%1$s` placeholder shown without its argument shows the raw placeholder («Passare a %1$s?»). */
class FormatStringUsageTest {
    /** Unit tests run in the module dir; from the repo's Android root as a fallback. Never skipped. */
    private val main: File = listOf(File("src/main"), File("app-chat/src/main")).firstOrNull { File(it, "res").isDirectory }
        ?: error("app-chat/src/main not found from ${File(".").absolutePath}")

    /** The strings moved to :core:chatui (SPEC 506) are read with `Res.string.x`; they are checked too. */
    private val shared: File = listOf(File("../core/chatui/src/commonMain/composeResources"), File("core/chatui/src/commonMain/composeResources"))
        .firstOrNull { it.isDirectory } ?: error("core/chatui composeResources not found from ${File(".").absolutePath}")

    /** The Kotlin of :core:chatui, where the screens moved to (SPEC 510). */
    private val sharedKotlin: File = File(shared.parentFile, "kotlin")

    private fun formatStrings(): Set<String> {
        val placeholder = Regex("""%(\d+\$)?[sd]""")
        val entry = Regex("""<string name="(\w+)"[^>]*>(.*?)</string>""", RegexOption.DOT_MATCHES_ALL)
        return (File(main, "res").walk().filter { it.name.startsWith("strings") } + shared.walk()).filter { it.extension == "xml" }
            .flatMap { f -> entry.findAll(f.readText()).filter { placeholder.containsMatchIn(it.groupValues[2]) }.map { it.groupValues[1] } }
            .toSet()
    }

    @Test fun noFormatStringShownWithoutItsArguments() {
        val names = formatStrings()
        assertTrue("code_mode_confirm_title" in names)
        val call = Regex("""stringResource\(\s*(?:R|Res)\.string\.(\w+)\s*\)""")
        val bad = (File(main, "kotlin").walk() + sharedKotlin.walk()).filter { it.extension == "kt" }.flatMap { f ->
            f.readLines().withIndex().flatMap { (i, line) ->
                call.findAll(line).filter { m ->
                    // allowed: a template kept in a val/argument and `.format`-ted later (`x = stringResource(...)`)
                    m.groupValues[1] in names && !line.substring(0, m.range.first).trimEnd().endsWith("=")
                }.map { "${f.name}:${i + 1}: ${it.groupValues[1]}" }
            }
        }.toList()
        assertTrue(bad.isEmpty(), "format strings without their arguments:\n${bad.joinToString("\n")}")
    }

    @Test fun modeConfirmTitleGetsTheModeLabel() {
        val src = File(sharedKotlin, "io/github/enricof64/eri/chat/ui/CodeModesUi.kt").readText()
        assertTrue("stringResource(Res.string.code_mode_confirm_title, codeModeLabel(target))" in src)
        for (dir in listOf("values", "values-it")) {
            val xml = File(shared, "$dir/chat_strings.xml").readText()
            assertTrue(Regex("""<string name="code_mode_confirm_title">[^<]*%1\${'$'}s""").containsMatchIn(xml), dir)
        }
    }
}
