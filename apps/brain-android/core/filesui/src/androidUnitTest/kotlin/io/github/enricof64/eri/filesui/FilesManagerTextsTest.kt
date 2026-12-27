// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The file-manager strings exist in English and Italian with the same keys and placeholders; the scan geometry is sane. */
class FilesManagerTextsTest {
    private fun strings(dir: String): Map<String, String> {
        val f = File("src/commonMain/composeResources/$dir/files_manager_strings.xml")
        assertTrue(f.isFile, "expected ${f.absolutePath}")
        return Regex("<string name=\"([a-z_]+)\">(.*?)</string>").findAll(f.readText()).associate { it.groupValues[1] to it.groupValues[2] }
    }

    @Test fun sameKeysAndPlaceholdersInBothLanguages() {
        val en = strings("values"); val it = strings("values-it")
        assertEquals(en.keys, it.keys)
        val ph = Regex("%\\d\\$[ds]")
        for ((k, v) in en) assertEquals(ph.findAll(v).map { m -> m.value }.toList(), ph.findAll(it.getValue(k)).map { m -> m.value }.toList(), "placeholders of $k")
    }

    @Test fun scanSampleSizeBringsLongSideUnderTheCap() {
        assertEquals(1, AndroidDocumentScan.sampleSize(1200, 1600))
        assertEquals(2, AndroidDocumentScan.sampleSize(3000, 4000))
        assertEquals(4, AndroidDocumentScan.sampleSize(6000, 8000))
    }

    @Test fun scanPageIsA4WideKeepingTheAspect() {
        assertEquals(595 to 841, AndroidDocumentScan.pageSize(1000, 1415))
    }

    @Test fun scanThumbnailSampleKeepsLongSideNearTheStripSize() {
        assertEquals(8, AndroidDocumentScan.sampleSize(3000, 4000, 256))
        assertEquals(1, AndroidDocumentScan.sampleSize(200, 300, 256))
    }
}
