// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class FinanceSectionsTest {
    @Test
    fun familyOnlyWhenTheServerSaysSo() {
        assertEquals(listOf(FinanceSection.HOME), visibleSections(null))
        assertEquals(listOf(FinanceSection.HOME), visibleSections(FinanceStatus(enabled = true)))
        val st = FinanceStatus(enabled = true, capabilities = mapOf(FinanceCapability.HOUSEHOLD to true))
        assertEquals(listOf(FinanceSection.HOME, FinanceSection.FAMILY), visibleSections(st))
        assertEquals(listOf(FinanceSection.HOME, FinanceSection.FAMILY), visibleSections(null, demo = true))
    }

    @Test
    fun setupNeededWhenOffOrNothingLinked() {
        assertTrue(FinanceStatus(enabled = false).needsSetup())
        assertTrue(FinanceStatus(enabled = true, reason = "nothing_linked").needsSetup())
        assertFalse(FinanceStatus(enabled = true).needsSetup())
    }
}
