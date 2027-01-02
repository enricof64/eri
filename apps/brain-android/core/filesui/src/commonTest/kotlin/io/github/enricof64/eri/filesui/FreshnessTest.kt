// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.files.BrowseState
import io.github.enricof64.eri.files.FilesOffline
import io.github.enricof64.eri.files.KeepDays
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class FreshnessTest {
    private val now = 1_800_000_000_000L

    @Test fun whileACachedListIsRefreshingTheLineSaysSoAndKnowsTheAge() {
        val s = BrowseState(refreshing = true, stale = FilesOffline(now - 300_000, 300_000))
        assertEquals(Freshness.Line(Freshness.Kind.REFRESHING, 300_000), Freshness.of(s, now))
    }

    @Test fun aFreshAnswerSaysNothingAndAnOlderOneSaysHowOld() {
        assertNull(Freshness.of(BrowseState(updatedAtMs = now - 20_000), now))
        assertEquals(Freshness.Line(Freshness.Kind.UPDATED, 180_000), Freshness.of(BrowseState(updatedAtMs = now - 180_000), now))
    }

    @Test fun anOfflineListHasItsOwnBannerSoNoLine() {
        assertNull(Freshness.of(BrowseState(offline = FilesOffline(now - 1, 1), refreshing = true), now))
        assertNull(Freshness.of(BrowseState(), now))
    }

    @Test fun theChoicesAreTheFourTheSettingOffersAndEachHasAText() {
        assertEquals(listOf(1, 7, 30, 0), KeepDays.CHOICES)
        assertEquals(4, KeepDays.CHOICES.map { keepLabel(it) }.toSet().size)
    }
}
