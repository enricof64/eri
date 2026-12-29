// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.test.Test
import kotlin.test.assertEquals

class TaxTextTest {
    @Test fun aKindCodeIsReadAsWords() {
        assertEquals("Health expenses", TaxText.kind("health_expenses"))
        assertEquals("Single", TaxText.kind("single"))
        assertEquals("", TaxText.kind(""))
    }

    @Test fun aWindowIsOneDayOrARange() {
        assertEquals("2027-06-01 - 2027-06-30", TaxText.window("2027-06-01", "2027-06-30"))
        assertEquals("2027-06-01", TaxText.window("2027-06-01", "2027-06-01"))
        assertEquals("2027-06-30", TaxText.window("", "2027-06-30"))
        assertEquals("", TaxText.window("soon", ""))
    }
}
