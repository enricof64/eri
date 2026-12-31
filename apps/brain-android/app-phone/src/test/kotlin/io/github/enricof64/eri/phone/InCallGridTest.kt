// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.InCallGrid
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The in-call grid: the video slot joins it as a centred third row, never alone elsewhere. */
class InCallGridTest {
    @Test fun withoutVideoTwoFullRows() = assertEquals(listOf(3, 3), InCallGrid.rows(false))

    @Test fun withVideoACentredThirdRow() {
        assertEquals(listOf(3, 3, 1), InCallGrid.rows(true))
        assertEquals(7, InCallGrid.rows(true).sum())
    }

    @Test fun videoOnlyWhenOfferedAndNotEmergency() {
        assertTrue(InCallGrid.showVideo(offered = true, emergency = false))
        assertFalse(InCallGrid.showVideo(offered = false, emergency = false))
        assertFalse(InCallGrid.showVideo(offered = true, emergency = true))
    }

    @Test fun recorderNoteOnlyWhenItExplainsSomething() {
        assertTrue(InCallGrid.showRecorderNote(canRecord = false, recording = false, emergency = false))
        assertFalse(InCallGrid.showRecorderNote(canRecord = true, recording = false, emergency = false))
        assertFalse(InCallGrid.showRecorderNote(canRecord = false, recording = true, emergency = false))
        assertFalse(InCallGrid.showRecorderNote(canRecord = false, recording = false, emergency = true))
    }
}
