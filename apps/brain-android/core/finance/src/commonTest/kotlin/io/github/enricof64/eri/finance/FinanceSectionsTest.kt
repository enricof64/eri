// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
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

    /** The proxy's own answer (`available`, no `enabled`) is what an app got from the server before the fix: it must NOT read as «switched off». */
    @Test
    fun theProxyStatusWithoutEnabledIsOn() {
        val st = BrainJson.decodeFromString(FinanceStatus.serializer(), """{"available":true,"reason":null,"contract_version":"1","provider":"wealthfolio","capabilities":{"net_worth":true}}""")
        assertFalse(st.enabled)
        assertTrue(st.isOn)
        assertFalse(st.needsSetup())
    }

    @Test
    fun anOffStatusSaysWhyWhenTheProxyDoesAndDisabledOtherwise() {
        fun off(json: String) = BrainJson.decodeFromString(FinanceStatus.serializer(), json)
        assertFalse(off("""{"available":false,"enabled":false,"reason":"finance.view_disabled"}""").isOn)
        assertEquals(FinanceReason.DISABLED, off("""{"available":false,"reason":"finance.view_disabled"}""").offReason())
        assertEquals(FinanceReason.NOT_LINKED, off("""{"available":false,"reason":"finance.not_linked"}""").offReason())
        assertEquals(FinanceReason.SERVER, off("""{"available":false,"reason":"finance.unavailable"}""").offReason())
        assertEquals(FinanceReason.DISABLED, FinanceStatus().offReason())
    }
}
