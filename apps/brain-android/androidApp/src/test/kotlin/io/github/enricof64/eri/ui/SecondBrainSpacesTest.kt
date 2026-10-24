package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.ui.sections.AppSection
import io.github.enricof64.eri.ui.spaces.SecondBrainSpaces
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §56: with spaces off nothing changes; in a work space only the space-aware sections are offered. */
class SecondBrainSpacesTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val two = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))

    @Test fun flagOffShowsEveryOldSectionAndNoSpacesPage() {
        val off = SpaceSnapshot()
        assertFalse(SecondBrainSpaces.offered(AppSection.SPAZI, off))
        assertEquals(AppSection.entries.filter { it != AppSection.SPAZI }, AppSection.entries.filter { SecondBrainSpaces.offered(it, off) })
    }

    @Test fun workSpaceKeepsOnlyTheSpaceAwareSections() {
        val w = SpaceSnapshot(true, two, work)
        assertTrue(SecondBrainSpaces.offered(AppSection.MEMORIE, w))
        assertTrue(SecondBrainSpaces.offered(AppSection.SPAZI, w))
        assertFalse(SecondBrainSpaces.offered(AppSection.CALENDARIO, w))
        assertFalse(SecondBrainSpaces.offered(AppSection.SALUTE, w))
        // personal again: everything back
        assertTrue(SecondBrainSpaces.offered(AppSection.SALUTE, w.copy(active = null)))
    }
}
