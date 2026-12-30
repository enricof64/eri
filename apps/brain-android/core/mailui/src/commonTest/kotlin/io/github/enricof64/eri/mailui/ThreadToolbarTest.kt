// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ThreadToolbarTest {
    @Test fun normalTextKeepsTheActionsBesideTheTitle() = assertFalse(threadActionsStacked(1f))

    @Test fun largeTextGivesTheTitleTheWholeWidth() {
        assertTrue(threadActionsStacked(1.3f))
        assertTrue(threadActionsStacked(1.6f))
    }
}
