// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.FilesError
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The error texts of the screens are the ones of i18n/src (one truth): same keys, same words, in both languages. */
class FilesUiTextsTest {
    private fun catalog(lang: String): Map<String, String> {
        val f = File("../../../../i18n/src/$lang/errors.json")
        assertTrue(f.isFile, "expected ${f.absolutePath}")
        return Regex("\"error\\.files\\.([a-z_]+)\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"").findAll(f.readText())
            .associate { it.groupValues[1] to it.groupValues[2].replace("\\\"", "\"").replace("\\\\", "\\") }
    }

    private fun resources(dir: String): Map<String, String> {
        val f = File("src/commonMain/composeResources/$dir/files_strings.xml")
        assertTrue(f.isFile, "expected ${f.absolutePath}")
        return Regex("<string name=\"error_files_([a-z_]+)\">(.*?)</string>").findAll(f.readText())
            .associate { it.groupValues[1] to it.groupValues[2].replace("\\'", "'").replace("&lt;", "<").replace("&amp;", "&").replace("\\\"", "\"") }
    }

    @Test fun englishAndItalianMatchTheCatalog() {
        assertEquals(catalog("en"), resources("values"))
        assertEquals(catalog("it"), resources("values-it"))
    }

    @Test fun everyErrorCodeHasAText() {
        val have = resources("values").keys
        for (c in FilesError.TEXT_CODES) assertTrue(c in have, "no text for $c")
        assertTrue("unknown" in have)
    }

    @Test fun uiStringsExistInBothLanguages() {
        fun keys(dir: String) = Regex("<string name=\"([a-z_]+)\"").findAll(File("src/commonMain/composeResources/$dir/files_strings.xml").readText()).map { it.groupValues[1] }.toSet()
        assertEquals(keys("values"), keys("values-it"))
    }
}
