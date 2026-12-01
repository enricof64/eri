// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.widgets

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class WidgetSnapshotsTest {
    @Test fun tasksRoundTrip() {
        val s = TaskWidgetSnapshot(updatedAt = 5, day = "2026-11-24", open = 3, rows = listOf(TaskWidgetRow("a", "Milk", "09:30", true)))
        assertEquals(s, WidgetSnapshots.decodeTasks(WidgetSnapshots.encode(s)))
    }

    @Test fun notesRoundTrip() {
        val s = NoteWidgetSnapshot(updatedAt = 9, rows = listOf(NoteWidgetRow("n1", "Ideas", 100)))
        assertEquals(s, WidgetSnapshots.decodeNotes(WidgetSnapshots.encode(s)))
    }

    @Test fun garbageDecodesToNull() {
        assertNull(WidgetSnapshots.decodeTasks("nope"))
        assertNull(WidgetSnapshots.decodeNotes(""))
    }

    @Test fun titlesAreOneLineAndShort() {
        assertEquals("a b c", WidgetSnapshots.clip("  a\n b\t c "))
        assertEquals(WidgetSnapshots.TITLE_MAX, WidgetSnapshots.clip("x".repeat(500)).length)
    }

    @Test fun linkTargets() {
        assertEquals("new", WidgetSnapshots.linkTarget("eri-task://new", "eri-task"))
        assertEquals("task/abc", WidgetSnapshots.linkTarget("ERI-TASK://task/abc/", "eri-task"))
        assertNull(WidgetSnapshots.linkTarget("eri-note://new", "eri-task"))
        assertNull(WidgetSnapshots.linkTarget("eri-task://", "eri-task"))
    }
}
