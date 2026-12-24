// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.test.Test
import kotlin.test.assertEquals

class FinanceMenuTest {
    @Test fun aRealProfileCanSignOutButNotLeaveADemo() =
        assertEquals(listOf(FinanceMenuItem.SETTINGS, FinanceMenuItem.ABOUT, FinanceMenuItem.SIGN_OUT), FinanceMenu.items(demo = false))

    @Test fun theDemoCanBeLeftButHasNothingToSignOutOf() =
        assertEquals(listOf(FinanceMenuItem.SETTINGS, FinanceMenuItem.ABOUT, FinanceMenuItem.LEAVE_DEMO), FinanceMenu.items(demo = true))

    @Test fun initialsAreTheFirstLettersOfTheFirstTwoWords() {
        assertEquals("EF", FinanceMenu.initials("Enrico Fam"))
        assertEquals("D", FinanceMenu.initials("demo"))
        assertEquals("AB", FinanceMenu.initials("  alice   bob  carol"))
        assertEquals("?", FinanceMenu.initials("  "))
    }
}
