// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.AccountSummary
import kotlin.test.Test
import kotlin.test.assertEquals

class AccountGroupingTest {
    private fun acc(id: String, value: Double, inst: String?, kind: String = "bank") =
        AccountSummary(id = id, name = "n$id", kind = kind, value = value, institution = inst)

    @Test
    fun groupsByInstitutionBiggestFirstAndKeepsNoInstitutionLast() {
        val rows = listOf(
            acc("a", 100.0, "Example Bank"), acc("b", 900.0, "Sample Credit", "investment"),
            acc("c", 5000.0, null), acc("d", 300.0, "Example Bank"),
        )
        val g = groupByInstitution(rows)
        assertEquals(listOf("Sample Credit", "Example Bank", ""), g.map { it.first })
        assertEquals(listOf("d", "a"), g[1].second.map { it.id })
    }
}
