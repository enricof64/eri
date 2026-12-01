// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.needsyou

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class NeedsYouRulesTest {
    private fun item(id: String, title: String = "Title $id", severity: String = "normal") =
        NeedsYouItem(id = id, kind = "approval", title = title, since = 1, severity = severity, action = NeedsYouAction(target = "approvals", id = id))

    private fun card(count: Int, vararg ids: String, degraded: List<String> = emptyList()) =
        NeedsYou(count = count, items = ids.map { item(it) }, degraded = degraded)

    @Test fun neverAnEmptyCard() {
        assertFalse(NeedsYouRules.shown(null))
        assertFalse(NeedsYouRules.shown(NeedsYou()))
        assertFalse(NeedsYouRules.shown(card(0)))
        assertFalse(NeedsYouRules.shown(card(2)))                                  // a count with no row has nothing to say
        assertFalse(NeedsYouRules.shown(NeedsYou(count = 1, items = listOf(item("a", title = " ")))))
        assertTrue(NeedsYouRules.shown(card(1, "a")))
    }

    @Test fun threeRowsAndTheRestIsCounted() {
        val c = card(7, "a", "b", "c", "d", "e")
        assertEquals(listOf("a", "b", "c"), NeedsYouRules.rows(c).map { it.id })
        assertEquals(4, NeedsYouRules.more(c))                                      // the TRUE count minus the rows drawn
        assertEquals(0, NeedsYouRules.more(card(2, "a", "b")))
        assertEquals(0, NeedsYouRules.more(card(1, "a", "b")))                      // never negative
    }

    @Test fun aGapInTheSourcesIsSaidAndWarningsAreMarked() {
        assertFalse(NeedsYouRules.partial(card(1, "a")))
        assertTrue(NeedsYouRules.partial(card(1, "a", degraded = listOf("ask"))))
        assertTrue(NeedsYouRules.warning(item("w", severity = "warning")))
        assertFalse(NeedsYouRules.warning(item("n")))
    }

    @Test fun theCollapsedRowShowsADotWhenAnyItemIsAWarning() {
        assertFalse(NeedsYouRules.anyWarning(card(2, "a", "b")))
        val c = NeedsYou(count = 5, items = listOf(item("a"), item("b"), item("c"), item("d", severity = "warning")))
        assertTrue(NeedsYouRules.anyWarning(c))                                     // even beyond the three rows drawn
        assertFalse(NeedsYouRules.anyWarning(NeedsYou(count = 1, items = listOf(item("a", title = " ", severity = "warning")))))
    }
}

class NeedsYouAfterReadTest {
    private val card = NeedsYou(count = 1, items = listOf(NeedsYouItem(id = "a", title = "T")))

    @Test fun aFailedReadKeepsWhatWasShown() {
        assertEquals(card, NeedsYouRules.afterRead(card, Result.failure(RuntimeException("offline"))))
    }

    @Test fun aServerThatStoppedOfferingTheCardClearsIt() {
        assertEquals(null, NeedsYouRules.afterRead(card, Result.success(null)))
    }

    @Test fun anAnswerReplacesTheOldCard() {
        val fresh = NeedsYou(count = 2, items = card.items)
        assertEquals(fresh, NeedsYouRules.afterRead(card, Result.success(fresh)))
    }
}
