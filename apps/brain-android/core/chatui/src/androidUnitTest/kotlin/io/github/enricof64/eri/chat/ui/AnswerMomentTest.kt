// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class AnswerMomentTest {
    @Test fun ringShrinksWithTheWindow() {
        assertEquals(1f, AnswerMoment.remainingFraction(60_000, 60_000))
        assertEquals(0.5f, AnswerMoment.remainingFraction(30_000, 60_000))
        assertEquals(0f, AnswerMoment.remainingFraction(-5, 60_000))
    }

    @Test fun ringNeverLeavesItsRange() {
        assertEquals(1f, AnswerMoment.remainingFraction(90_000, 60_000))
        assertEquals(1f, AnswerMoment.remainingFraction(10, 0))
    }

    @Test fun caretStaysVisible() {
        assertTrue(AnswerMoment.caretAlpha(0f) >= 0.35f)
        assertEquals(1f, AnswerMoment.caretAlpha(1f))
        assertEquals(1f, AnswerMoment.caretAlpha(7f))
    }
}
