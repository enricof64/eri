// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ConflictNamesTest {
    private fun name(n: String) = ConflictNames.conflictName(n, DeviceLabel.ANDROID, "2027-01-02")

    @Test fun theTagGoesBeforeTheExtension() = assertEquals("plan (conflict Android 2027-01-02).txt", name("plan.txt"))

    @Test fun aNameWithoutAnExtensionGetsTheTagAtTheEnd() = assertEquals("README (conflict Android 2027-01-02)", name("README"))

    @Test fun theExtensionIsWhatFollowsTheLastDot() {
        val n = name("archive.tar.gz")
        assertEquals("archive.tar (conflict Android 2027-01-02).gz", n)
        // the sync folders' reader gives the original name back
        assertEquals("archive.tar.gz", Regex("""^(.+) \(conflict [^()]*\)(\.[^.]+)?$""").matchEntire(n)!!.let { it.groupValues[1] + it.groupValues[2] })
    }

    @Test fun aLeadingDotIsNotAnExtension() = assertEquals(".profile (conflict Android 2027-01-02)", name(".profile"))

    @Test fun aLongNameIsCutToTheServersLimitAndStaysValid() {
        val n = name("a".repeat(250) + ".md")
        assertTrue(n.encodeToByteArray().size <= FilesNames.MAX_NAME_BYTES)
        assertTrue(n.endsWith(" (conflict Android 2027-01-02).md"))
        assertEquals(null, FilesNames.problem(n))
        // multi-byte letters and a pair that must not be split
        val wide = name("é".repeat(140) + "📄".repeat(10) + ".txt")
        assertTrue(wide.encodeToByteArray().size <= FilesNames.MAX_NAME_BYTES)
        assertEquals(null, FilesNames.problem(wide))
        // a cut pair would come back as `?` from the UTF-8 encoding
        assertEquals(wide, wide.encodeToByteArray().decodeToString())
    }

    @Test fun aTakenNameGetsANumberFromUniqueName() {
        val first = name("plan.txt")
        assertEquals("plan (conflict Android 2027-01-02) (2).txt", FilesNames.uniqueName(first, listOf(first), NoNormalizer))
    }

    @Test fun theDeviceAndTheDateAreCleaned() {
        assertEquals("a (conflict Phone 2027-01-02).txt", ConflictNames.conflictName("a.txt", "Phone)/(", "2027-01-02\n"))
    }
}
