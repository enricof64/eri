// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.nav

import io.github.enricof64.eri.brainshell.MoreSection
import io.github.enricof64.eri.brainshell.sections.IOS_SECTIONS
import io.github.enricof64.eri.brainshell.sections.appSection
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC 605: the map section → screen and the tiles of «Altro» are the same on both platforms. */
class AltroNavTest {
    private val none: @androidx.compose.runtime.Composable () -> Unit = {}

    private fun all() = SectionScreens(
        memories = none, journal = none, notifications = none, calendar = none, files = none, wiki = none, tasks = none, news = none,
        contacts = none, calls = none, map = none, finance = none, health = none, graph = none, system = none, spaces = none, projects = none,
    )

    @Test fun everySectionButTheTwoTabsHasAScreenSlot() {
        val screens = all()
        AppSection.entries.filter { it != AppSection.OGGI && it != AppSection.ERI }.forEach { assertNotNull(screens.of(it), it.name) }
        assertNull(screens.of(AppSection.OGGI))
        assertNull(screens.of(AppSection.ERI))
    }

    @Test fun aPlatformWithoutASectionDrawsNothingForIt() {
        val ios = SectionScreens(notifications = none)
        assertNotNull(ios.of(AppSection.NOTIFICHE))
        assertNull(ios.of(AppSection.TASK))
        assertNull(ios.of(AppSection.MAPPA))
    }

    @Test fun everyDestinationOfTheIosShellIsASectionOfAltroExceptSettings() {
        MoreSection.entries.filter { it != MoreSection.SETTINGS }.forEach { m ->
            val s = m.appSection()
            assertNotNull(s, m.name)
            assertFalse(s.inBar, "$m is in the bar")
            assertTrue(s in ALTRO_ORDER, "$m is not in the order of Altro")
        }
        assertNull(MoreSection.SETTINGS.appSection())
    }

    @Test fun theIosSectionsAreTheOnesItOpens() {
        assertEquals(MoreSection.entries.size - 1, IOS_SECTIONS.size)
        assertEquals(IOS_SECTIONS.values.toSet(), MoreSection.entries.filter { it != MoreSection.SETTINGS }.toSet())
    }

    @Test fun theOrderOfAltroNamesEverySectionOutsideTheBar() {
        assertEquals(AppSection.entries.filter { !it.inBar }.toSet(), ALTRO_ORDER.toSet())
        assertEquals(ALTRO_ORDER.size, ALTRO_ORDER.toSet().size)
    }
}
