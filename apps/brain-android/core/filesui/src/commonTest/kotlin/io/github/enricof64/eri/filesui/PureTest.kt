// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class PureTest {
    @Test fun sizes() {
        assertEquals("0 B", FilesFormat.size(0)); assertEquals("1023 B", FilesFormat.size(1023))
        assertEquals("1 KB", FilesFormat.size(1024)); assertEquals("1.5 KB", FilesFormat.size(1536))
        assertEquals("12.3 MB", FilesFormat.size(12_900_000)); assertEquals("2 GB", FilesFormat.size(2L * 1024 * 1024 * 1024))
    }

    @Test fun dates() {
        assertEquals("", FilesFormat.date(0))
        assertEquals("1970-01-01", FilesFormat.date(1))
        assertEquals("2026-12-21", FilesFormat.date(1_797_854_400))
        assertEquals("2024-02-29", FilesFormat.date(1_709_164_800))
    }

    @Test fun ages() {
        assertEquals(FilesFormat.Age(FilesFormat.Unit.NOW, 0), FilesFormat.age(1000))
        assertEquals(FilesFormat.Age(FilesFormat.Unit.MINUTES, 5), FilesFormat.age(5 * 60_000L))
        assertEquals(FilesFormat.Age(FilesFormat.Unit.HOURS, 2), FilesFormat.age(2 * 3_600_000L))
        assertEquals(FilesFormat.Age(FilesFormat.Unit.DAYS, 3), FilesFormat.age(3 * 86_400_000L))
    }

    @Test fun officeBlocks() {
        val d = OfficeBlocks.parse(
            """{"format":"xlsx","truncated":true,"blocks":[{"t":"heading","level":2,"text":"Budget"},{"t":"para","text":"Alice"},
               {"t":"table","name":"S1","rows":[["a","b"],["1","2"]],"more_rows":true,"more_cols":false},{"t":"image"},{"t":"slide","n":3},{"t":"weird"}]}""",
        )
        assertEquals("xlsx", d.format); assertTrue(d.truncated); assertEquals(5, d.blocks.size)
        assertEquals(OfficeBlock.Heading(2, "Budget"), d.blocks[0])
        val t = assertIs<OfficeBlock.Table>(d.blocks[2]); assertEquals(listOf("1", "2"), t.rows[1]); assertTrue(t.moreRows)
    }

    @Test fun anUnreadableBodyIsEmptyNotAnError() {
        assertTrue(OfficeBlocks.parse("not json").blocks.isEmpty())
        assertTrue(OfficeBlocks.parse("""{"blocks":"x"}""").blocks.isEmpty())
    }
}
