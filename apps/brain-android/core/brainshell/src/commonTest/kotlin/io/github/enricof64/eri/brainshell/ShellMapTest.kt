// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.ShellNav
import io.github.enricof64.eri.brainshell.nav.ShellState as FrameState
import io.github.enricof64.eri.brainshell.nav.ShellTab as FrameTab
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** SPEC 622: the router of iOS and the shared frame say the same thing about where the shell is. */
class ShellMapTest {
    @Test fun everyTabGoesThereAndBack() {
        for (t in ShellTab.entries) assertEquals(t, ShellMap.tab(ShellMap.tab(t)))
        for (t in FrameTab.entries) assertEquals(t, ShellMap.tab(ShellMap.tab(t)))
    }

    @Test fun everySectionOfAltroGoesThereAndBack() {
        for (m in MoreSection.entries) {
            val s = ShellState(tab = ShellTab.MORE, sub = m, from = ShellTab.TODAY)
            val f = ShellMap.toFrame(s)
            if (m == MoreSection.SETTINGS) assertNull(f.sub) else assertEquals(m, ShellMap.fromFrame(s, f).sub)
            assertEquals(FrameTab.ALTRO, f.tab)
            assertEquals(FrameTab.OGGI, f.from)
        }
    }

    @Test fun theFramesMovesBecomeTheRoutersMoves() {
        var r = ShellState()
        // a tile of «Altro» opened from Oggi's bell, then Back
        val opened = ShellNav.open(ShellMap.toFrame(r), AppSection.NOTIFICHE)
        r = ShellMap.fromFrame(r, opened)
        assertEquals(MoreSection.NOTIFICATIONS, r.sub); assertEquals(ShellTab.TODAY, r.from)
        r = ShellMap.fromFrame(r, ShellNav.back(ShellMap.toFrame(r))!!)
        assertNull(r.sub); assertEquals(ShellTab.TODAY, r.tab)
        // a tap on the ERI slot
        r = ShellMap.fromFrame(r, ShellNav.go(ShellMap.toFrame(r), FrameTab.ERI))
        assertEquals(ShellTab.CHAT, r.tab)
    }

    @Test fun anyMoveOfTheFrameLeavesSettings() {
        val s = ShellState(tab = ShellTab.MORE, sub = MoreSection.SETTINGS, from = ShellTab.TODAY)
        assertNull(ShellMap.fromFrame(s, ShellNav.go(ShellMap.toFrame(s), FrameTab.AGENDA)).sub)
        // the tap on «Altro» itself shows the grid
        assertNull(ShellMap.fromFrame(s, ShellNav.go(ShellMap.toFrame(s), FrameTab.ALTRO)).sub)
    }
}
