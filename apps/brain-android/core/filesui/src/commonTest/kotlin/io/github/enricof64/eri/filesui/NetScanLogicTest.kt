// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import kotlin.test.Test
import kotlin.test.assertEquals

class NetScanLogicTest {
    @Test fun scanNamesUseTheCivilDate() {
        assertEquals("1970-01-01", civilDate(0))
        assertEquals("2026-12-28", civilDate(1_798_416_000_000L + 3_600_000L))
        assertEquals("2024-02-29", civilDate(1_709_164_800_000L))
        assertEquals("1969-12-31", civilDate(-1))
    }
}
