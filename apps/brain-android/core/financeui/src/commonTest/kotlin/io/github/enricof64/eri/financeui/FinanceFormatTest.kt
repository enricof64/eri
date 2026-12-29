// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.test.Test
import kotlin.test.assertEquals

class FinanceFormatTest {
    private val en = NumberStyle(",", ".", "%1\$s%2\$s")
    private val it = NumberStyle(".", ",", "%2\$s %1\$s")

    @Test
    fun groupsAndRounds() {
        assertEquals("0", FinanceFormat.number(0.0, en))
        assertEquals("999", FinanceFormat.number(999.4, en))
        assertEquals("1,000", FinanceFormat.number(999.5, en))
        assertEquals("1,234,568", FinanceFormat.number(1234567.8, en))
        assertEquals("1.234.567,80", FinanceFormat.number(1234567.8, it, cents = true))
        assertEquals("12,05", FinanceFormat.number(12.05, it, cents = true))
        assertEquals("5.00", FinanceFormat.number(4.999, en, cents = true))
    }

    @Test
    fun moneyPlacesTheSymbolAndTheSign() {
        assertEquals("€98,000", FinanceFormat.money(98000.0, "EUR", en))
        assertEquals("98.000 €", FinanceFormat.money(98000.0, "EUR", it))
        assertEquals("−€1,250", FinanceFormat.money(-1250.0, "EUR", en))
        assertEquals("CHF10", FinanceFormat.money(10.0, "chf", en))
        assertEquals("SEK10", FinanceFormat.money(10.0, "sek", en))
        // a value that rounds to zero never reads «−€0»
        assertEquals("€0", FinanceFormat.money(-0.2, "EUR", en))
    }

    @Test
    fun aShareIsWrittenWithAtMostTwoDecimalsAndTheMarkOfTheLanguage() {
        assertEquals("50", FinanceFormat.share(50.0, en))
        assertEquals("67.97", FinanceFormat.share(67.97, en))
        assertEquals("32,03", FinanceFormat.share(32.03, it))
        assertEquals("33.3", FinanceFormat.share(33.3, en))
        assertEquals("100", FinanceFormat.share(99.999, en))
    }

    @Test
    fun signedMovements() {
        assertEquals("+€12.50", FinanceFormat.signed(12.5, "EUR", en))
        assertEquals("−€12.50", FinanceFormat.signed(-12.5, "EUR", en))
        assertEquals("€0.00", FinanceFormat.signed(0.001, "EUR", en))
    }
}
