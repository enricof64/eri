// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.FavouriteNumberChoice
import io.github.enricof64.eri.phone.domain.FavouriteNumberChoice.Decision
import io.github.enricof64.eri.phone.domain.LabelledValue
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs

class FavouriteNumberChoiceTest {
    // invented numbers
    private val M = "+33 6 00 00 00 01" // privacy-guard: allow (invented number)
    private val MX = "0033600000001" // privacy-guard: allow (invented number)
    private val L = "+33 1 00 00 00 09" // privacy-guard: allow (invented number)
    private val W = "+33 1 00 00 00 08" // privacy-guard: allow (invented number)

    private fun p(n: String, key: String) = LabelledValue(n, key)

    @Test fun oneNumberIsStarredWithoutAsking() {
        assertEquals(Decision.Direct(M), FavouriteNumberChoice.decide(listOf(p(M, "mobile")), listOf(M)))
    }

    @Test fun theSameNumberListedTwiceIsStillOneNumber() {
        assertEquals(Decision.Direct(M), FavouriteNumberChoice.decide(listOf(p(M, "mobile"), p(MX, "other")), listOf(M)))
    }

    @Test fun severalNumbersAskAndKeepTheirLabels() {
        val d = assertIs<Decision.Ask>(FavouriteNumberChoice.decide(listOf(p(L, "home"), p(M, "mobile"), p(W, "work")), listOf(M, L, W)))
        assertEquals(listOf("home", "mobile", "work"), d.options.map { it.typeKey })
        assertEquals(1, d.preselected)
    }

    @Test fun onlyTheCurrentMainIsPreselected() {
        val d = assertIs<Decision.Ask>(FavouriteNumberChoice.decide(listOf(p(L, "home"), p(W, "work")), listOf("+33 1 00 00 00 07"))) // privacy-guard: allow (invented number)
        assertEquals(-1, d.preselected)
        assertEquals(-1, assertIs<Decision.Ask>(FavouriteNumberChoice.decide(listOf(p(L, "home"), p(W, "work")), emptyList())).preselected)
    }

    @Test fun formattingDoesNotMatterForPreselection() {
        val d = assertIs<Decision.Ask>(FavouriteNumberChoice.decide(listOf(p(L, "home"), p(M, "mobile")), listOf(MX)))
        assertEquals(1, d.preselected)
    }

    @Test fun noNumbersIsNothingToStore() {
        assertEquals(Decision.Direct(null), FavouriteNumberChoice.decide(emptyList(), emptyList()))
    }
}
