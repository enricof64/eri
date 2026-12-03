// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.nav

import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.brainshell.spaces.SecondBrainSpaces
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §56, §131, 834: with spaces off nothing changes; no remembered space narrows Second Brain; Progetti needs a work space. */
class SecondBrainSpacesTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val two = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))

    @Test fun flagOffShowsEveryOldSectionAndNoSpacesPage() {
        val off = SpaceSnapshot()
        assertFalse(SecondBrainSpaces.offered(AppSection.SPAZI, off))
        assertFalse(SecondBrainSpaces.offered(AppSection.PROGETTI, off))
        assertEquals(AppSection.entries.filter { it != AppSection.SPAZI && it != AppSection.PROGETTI }, AppSection.entries.filter { SecondBrainSpaces.offered(it, off) })
    }

    /** The features that lived in the Work lens are one tile of «Altro» now: there for a person with a work space, absent otherwise. */
    @Test fun progettiIsATileOfAltroOnlyWithAWorkSpace() {
        assertTrue(SecondBrainSpaces.offered(AppSection.PROGETTI, SpaceSnapshot(true, two)))
        assertFalse(SecondBrainSpaces.offered(AppSection.PROGETTI, SpaceSnapshot(true, two.take(1))))   // only the personal space
        assertFalse(SecondBrainSpaces.offered(AppSection.PROGETTI, SpaceSnapshot(false, two)))          // spaces off
        assertFalse(AppSection.PROGETTI.inBar)
        assertTrue(AppSection.PROGETTI in ALTRO_ORDER)
    }

    @Test fun aRememberedWorkSpaceNoLongerNarrowsTheSections() {
        // SPEC §131: no active space — the personal shell offers every section; «Spazi» with spaces on
        val w = SpaceSnapshot(true, two, work)
        assertEquals(AppSection.entries, AppSection.entries.filter { SecondBrainSpaces.offered(it, w) })
        assertTrue(SecondBrainSpaces.offered(AppSection.SALUTE, w))
        assertTrue(SecondBrainSpaces.offered(AppSection.SPAZI, w.copy(active = null)))
    }
}
