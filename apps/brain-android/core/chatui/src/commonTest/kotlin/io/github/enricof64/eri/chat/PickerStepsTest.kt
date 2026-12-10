// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.PickerSteps
import io.github.enricof64.eri.shared.history.StyleOption
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The model picker's sliders: stop <-> position mapping, snapping, and which controls are adjustable at all. */
class PickerStepsTest {
    private fun style(vararg ids: Int, default: Int? = null) = ids.map { StyleOption(it, mapOf("en" to "s$it"), isDefault = it == default) }

    @Test fun reasoningMapsEachOptionToItsPositionAndBack() {
        val s = PickerSteps.reasoning(listOf("off", "low", "medium", "high"), recommended = "medium")
        assertEquals(listOf(0, 1, 2, 3), listOf("off", "low", "medium", "high").map { s.indexOf(it) })
        assertEquals(2, s.recommended); assertEquals(2, s.start)
        assertEquals(2, s.steps); assertEquals(3, s.last)
        assertEquals(2f / 3f, s.recommendedFraction())
        assertTrue(s.adjustable)
    }

    @Test fun aStaleOrMissingValueReadsAsTheRecommendedStopWithoutBeingStored() {
        val s = PickerSteps.reasoning(listOf("low", "medium", "high"), recommended = "high")
        assertEquals(2, s.indexOf("max")); assertEquals(2, s.indexOf(null))
        assertEquals(0, PickerSteps.reasoning(listOf("low", "high"), recommended = null).indexOf("zzz"))
        assertEquals(0, PickerSteps.reasoning(listOf("low", "high"), recommended = "gone").indexOf(null))
        assertNull(PickerSteps.reasoning(listOf("low", "high"), recommended = null).recommendedFraction())
    }

    @Test fun snapRoundsToTheNearestStopAndStaysInRange() {
        val s = PickerSteps.reasoning(listOf("a", "b", "c", "d"), null)
        assertEquals(0, s.snap(0.49f)); assertEquals(1, s.snap(0.5f)); assertEquals(1, s.snap(1.4f))
        assertEquals(3, s.snap(9f)); assertEquals(0, s.snap(-3f)); assertEquals(0, s.snap(Float.NaN))
    }

    @Test fun styleSortsByIdAndStartsOnTheModelsDefaultStop() {
        val s = PickerSteps.style(style(2, -1, 0, 1, -2, default = 1))
        assertEquals(listOf(-2, -1, 0, 1, 2), s.stops)
        assertEquals(3, s.start); assertEquals(3, s.indexOf(null)); assertEquals(0, s.indexOf(-2)); assertEquals(4, s.indexOf(2))
        assertEquals(2, PickerSteps.style(style(-2, -1, 0, 1, 2)).start)         // no default stop: neutral (0)
        assertEquals(1, PickerSteps.style(style(-1, 1)).start)                    // nothing neutral: the middle
        assertEquals(listOf(-2, 2), PickerSteps.style(style(2, -2, 2)).stops)     // a repeated id is one stop
    }

    @Test fun fewerThanTwoStopsCannotBeSlid() {
        val one = PickerSteps.reasoning(listOf("on"), recommended = "on")
        assertFalse(one.adjustable); assertEquals(0, one.steps); assertNull(one.recommendedFraction()); assertEquals(0, one.snap(5f))
        val none = PickerSteps.reasoning(emptyList(), null)
        assertFalse(none.adjustable); assertEquals(0, none.snap(1f)); assertEquals(0, none.indexOf("x"))
        assertFalse(PickerSteps.style(emptyList()).adjustable)
        assertEquals(0, PickerSteps.style(style(0)).steps)
        assertEquals(1, PickerSteps.reasoning(listOf("off", "on"), null).run { steps + 1 })   // a two-stop switch has no inner steps
    }
}
