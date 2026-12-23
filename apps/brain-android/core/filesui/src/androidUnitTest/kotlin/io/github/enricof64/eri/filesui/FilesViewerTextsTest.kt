// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The viewer and search strings exist in English and Italian with the same keys and the same placeholders. */
class FilesViewerTextsTest {
    private fun strings(dir: String): Map<String, String> {
        val f = File("src/commonMain/composeResources/$dir/files_viewer_strings.xml")
        assertTrue(f.isFile, "expected ${f.absolutePath}")
        return Regex("<string name=\"([a-z_]+)\">(.*?)</string>").findAll(f.readText()).associate { it.groupValues[1] to it.groupValues[2] }
    }

    @Test fun sameKeysAndPlaceholdersInBothLanguages() {
        val en = strings("values"); val it = strings("values-it")
        assertEquals(en.keys, it.keys)
        val ph = Regex("%\\d\\$[ds]")
        for ((k, v) in en) assertEquals(ph.findAll(v).map { m -> m.value }.toList(), ph.findAll(it.getValue(k)).map { m -> m.value }.toList(), "placeholders of $k")
    }
}
