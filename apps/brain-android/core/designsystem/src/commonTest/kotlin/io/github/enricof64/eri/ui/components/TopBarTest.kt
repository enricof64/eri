// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import kotlin.test.Test
import kotlin.test.assertEquals

class TopBarTest {
    @Test fun initialsTakeTwoLetters() {
        assertEquals("AF", accountInitials("Alex Fam"))
        assertEquals("L", accountInitials("@luna:example.org"))
        assertEquals("AB", accountInitials("  alice   bob  carol"))
    }

    @Test fun initialsFallBackToQuestionMark() {
        assertEquals("?", accountInitials("  "))
        assertEquals("?", accountInitials(""))
    }
}
