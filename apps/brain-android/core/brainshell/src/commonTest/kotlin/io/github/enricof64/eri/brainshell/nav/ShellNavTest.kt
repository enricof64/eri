// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.nav

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The shell's navigation (redesign v1): 5 tabs, sub-sections under «Altro», Back to where you came from. */
class ShellNavTest {
    private val start = ShellState()

    @Test fun everySectionIsReachable() {
        // nothing is lost: every section opens either as a tab or as a sub-section
        AppSection.entries.forEach { s ->
            val st = ShellNav.open(start, s)
            assertEquals(s, st.section, "$s")
        }
        assertEquals(setOf(AppSection.OGGI, AppSection.ERI, AppSection.CALENDARIO, AppSection.MEMORIE),
            AppSection.entries.filter { ShellNav.tabOf(it) != null }.toSet())
        assertTrue(AppSection.entries.filter { ShellNav.tabOf(it) == null }.all { !it.inBar })
        // the «Altro» grid shows them all, in the design's order first
        assertEquals(AppSection.entries.filter { !it.inBar }.toSet(), io.github.enricof64.eri.brainshell.nav.ALTRO_ORDER.toSet())
        assertEquals(AppSection.NOTIFICHE, io.github.enricof64.eri.brainshell.nav.ALTRO_ORDER.first())
    }

    @Test fun backFromASubSectionReturnsWhereItWasOpened() {
        val fromOggi = ShellNav.open(start, AppSection.FINANZA)
        assertEquals(ShellTab.ALTRO, fromOggi.tab)
        assertEquals(ShellTab.OGGI, fromOggi.from)
        assertEquals(ShellState(ShellTab.OGGI, null, ShellTab.OGGI), ShellNav.back(fromOggi))

        val altro = ShellNav.go(start, ShellTab.ALTRO)
        val fromAltro = ShellNav.open(altro, AppSection.SALUTE)
        assertEquals(ShellTab.ALTRO, ShellNav.back(fromAltro)!!.tab)
        assertNull(ShellNav.back(fromAltro)!!.sub)

        // a deep link while on ERI: Back returns to ERI
        val eri = ShellNav.go(start, ShellTab.ERI)
        assertEquals(ShellTab.ERI, ShellNav.back(ShellNav.open(eri, AppSection.CHIAMATE))!!.tab)
        // from one sub-section to another keeps the origin
        val chained = ShellNav.open(fromOggi, AppSection.CONTATTI)
        assertEquals(ShellTab.OGGI, chained.from)
    }

    @Test fun backFromATabGoesToOggiThenLeaves() {
        ShellTab.entries.filter { it != ShellTab.OGGI }.forEach { t ->
            assertEquals(ShellTab.OGGI, ShellNav.back(ShellNav.go(start, t))!!.tab)
        }
        assertNull(ShellNav.back(start))
    }

    @Test fun tabRequestsAndSaving() {
        assertEquals(ShellTab.ERI, ShellNav.fromTabRequest(start, 1).tab)
        assertEquals(ShellTab.OGGI, ShellNav.fromTabRequest(ShellNav.go(start, ShellTab.MEMORIE), 0).tab)
        val st = ShellNav.open(ShellNav.go(start, ShellTab.AGENDA), AppSection.WIKI)
        assertEquals(st, ShellNav.restore(ShellNav.save(st)))
        assertEquals(start, ShellNav.restore(ShellNav.save(start)))
        assertEquals(start, ShellNav.restore(listOf("bogus", "OGGI", "?")).copy(from = ShellTab.ALTRO))
        assertEquals(450L, ShellNav.LONG_PRESS_MS)
    }

    @Test fun personalBarIsUnchanged() {
        // the personal shell's tabs, in order: a work space must not have touched them (from WorkShellTest, SPEC 562)
        assertEquals(listOf("OGGI", "AGENDA", "ERI", "MEMORIE", "ALTRO"), ShellTab.entries.map { it.name })
        assertEquals(ShellState(), ShellNav.restore(ShellNav.save(ShellState())))
    }
}
