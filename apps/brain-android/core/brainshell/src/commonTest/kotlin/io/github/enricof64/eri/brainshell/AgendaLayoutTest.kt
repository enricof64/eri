// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.AgendaLayout
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class AgendaLayoutTest {
    @Test fun gridsStayAtNormalAndMildFontScales() {
        assertFalse(AgendaLayout.useDayList(1.0f))
        assertFalse(AgendaLayout.useDayList(1.3f))
    }

    @Test fun dayListTakesOverAtLargeFonts() {
        assertTrue(AgendaLayout.useDayList(1.31f))
        assertTrue(AgendaLayout.useDayList(2.0f))
    }

    @Test fun floorIsEleven() = assertEquals(11f, AgendaLayout.FLOOR_SP)
}
