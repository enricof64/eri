// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** English and Italian say the same things: same keys, same placeholders, nothing empty. */
class ResourcesTest {
    private fun read(dir: String): Map<String, String> {
        val files = File("src/commonMain/composeResources/$dir").listFiles { f -> f.name.startsWith("strings") && f.name.endsWith(".xml") }.orEmpty().sortedBy { it.name }
        assertTrue(files.any { it.name == "strings.xml" }, dir)
        return files.flatMap { f -> Regex("""<string name="([^"]+)">(.*?)</string>""", RegexOption.DOT_MATCHES_ALL).findAll(f.readText()).map { it.groupValues[1] to it.groupValues[2] }.toList() }.toMap()
    }

    @Test fun sameKeysAndPlaceholders() {
        val en = read("values"); val it = read("values-it")
        assertEquals(en.keys, it.keys)
        val ph = Regex("""%\d\$[sd]""")
        for ((k, v) in en) {
            assertEquals(ph.findAll(v).map { m -> m.value }.sorted().toList(), ph.findAll(it.getValue(k)).map { m -> m.value }.sorted().toList(), "placeholders of $k")
            assertTrue(v.isNotBlank() && it.getValue(k).isNotBlank(), "empty $k")
        }
    }

    @Test fun monthArraysHaveTwelve() {
        for (d in listOf("values", "values-it")) {
            val t = File("src/commonMain/composeResources/$d/strings.xml").readText()
            assertEquals(12, Regex("""<item>""").findAll(t.substringAfter("months_short").substringBefore("</string-array>")).count(), d)
        }
    }
}
