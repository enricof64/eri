// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.mail.SwipeAction
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MailPolishTest {
    @Test fun everySwipeActionButNoneHasATone() {
        SwipeAction.entries.filter { it != SwipeAction.NONE }.forEach { assertNotNull(MailPolish.toneOf(it), it.name) }
        assertNull(MailPolish.toneOf(SwipeAction.NONE))
        assertEquals(SwipeTone.ROSE, MailPolish.toneOf(SwipeAction.TRASH))
    }

    @Test fun tintIsStableAndInRange() {
        val a = MailPolish.tintIndex("Nova@Example.org ", 4)
        assertEquals(a, MailPolish.tintIndex("nova@example.org", 4))
        listOf("luna@example.org", "", "x", "A very long sender name with spaces").forEach { assertTrue(MailPolish.tintIndex(it, 4) in 0..3) }
        assertEquals(0, MailPolish.tintIndex("anything", 0))
    }

    @Test fun undoRingEmptiesTowardsTheDeadline() {
        assertEquals(1f, MailPolish.undoLeft(1_000, 6_000, 5_000))
        assertEquals(0.5f, MailPolish.undoLeft(3_500, 6_000, 5_000))
        assertEquals(0f, MailPolish.undoLeft(9_000, 6_000, 5_000))
        assertEquals(0f, MailPolish.undoLeft(0, 0, 0))
    }
}
