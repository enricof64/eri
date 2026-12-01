// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * A few texts are read by Compose (from `:core:messaggi`'s composeResources) AND by Android-only code (a notification,
 * a Toast, a view model, from `res/`): they live in both places (SPEC 530). This test keeps the two copies equal, in
 * English and in Italian, so one is never edited without the other.
 */
class SharedStringsInSyncTest {
    private val androidRes = File("src/main/res")
    private val shared = File("../core/messaggi/src/commonMain/composeResources")

    private fun load(dir: File): Map<String, String> {
        val out = linkedMapOf<String, String>()
        dir.listFiles { f -> f.name.endsWith(".xml") }.orEmpty().sortedBy { it.name }.forEach { f ->
            Regex("""<string\s+name="(\w+)"[^>]*>(.*?)</string>""", RegexOption.DOT_MATCHES_ALL)
                .findAll(f.readText()).forEach { out[it.groupValues[1]] = it.groupValues[2] }
        }
        return out
    }

    /** What the person reads: Android's escapes (`\'`, `\"`, `\@`, `\n`) and Compose's (`\n`) resolved, entities decoded. */
    private fun shown(raw: String): String =
        raw.trim().replace(Regex("""\\(.)""")) { if (it.groupValues[1] == "n") "\n" else it.groupValues[1] }
            .replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")

    @Test
    fun texts_that_live_in_both_places_are_equal() {
        var both = 0
        for (lang in listOf("values", "values-it")) {
            val a = load(File(androidRes, lang))
            val s = load(File(shared, lang))
            assertTrue(s.isNotEmpty(), "no shared strings found in $shared/$lang (run from app-messaggi/)")
            for ((k, v) in s) {
                val android = a[k] ?: continue
                both++
                assertEquals(shown(android), shown(v), "$lang/$k differs between res/ and :core:messaggi composeResources")
            }
        }
        assertTrue(both > 0)
    }

    @Test
    fun no_bare_format_in_shared_strings() {
        // Compose Resources fills only positional arguments (%1$s, %2$d) and does not collapse %%.
        for (lang in listOf("values", "values-it")) {
            for ((k, v) in load(File(shared, lang))) {
                assertTrue(!Regex("""%(?!\d+\$[sd])""").containsMatchIn(v), "$lang/$k has a non-positional %: $v")
            }
        }
    }
}
