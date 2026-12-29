// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.test.Test
import kotlin.test.assertEquals

class CategoriesTextTest {
    @Test fun theConfidenceIsAWholePercentInsideZeroAndOneHundred() {
        assertEquals(87, CategoriesText.percent(0.875))
        assertEquals(100, CategoriesText.percent(1.7))
        assertEquals(0, CategoriesText.percent(-0.2))
    }

    @Test fun aDayIsTenCharactersOrNothing() {
        assertEquals("2026-10-09", CategoriesText.day("2026-10-09T08:00:00+00:00"))
        assertEquals("", CategoriesText.day("soon"))
        assertEquals("", CategoriesText.day(""))
    }
}
