// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.sync.TaskMerge
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Conflict rules: the same task changed here and elsewhere before a sync. */
class TaskMergeTest {
    private val base = TaskFields(title = "Pagare bolletta", notes = "luce", due = "2026-10-16", labels = listOf("casa", "bollette"))

    @Test fun eachSideKeepsItsOwnChanges() {
        val local = base.copy(title = "Pagare bolletta luce")
        val remote = base.copy(due = "2026-10-20", priority = 3)
        val m = TaskMerge.merge(base, local, remote)
        assertEquals("Pagare bolletta luce", m.title)
        assertEquals("2026-10-20", m.due)
        assertEquals(3, m.priority)
    }

    @Test fun bothChangedThePhoneWins() {
        val m = TaskMerge.merge(base, base.copy(due = "2026-10-18"), base.copy(due = "2026-10-20"))
        assertEquals("2026-10-18", m.due)
    }

    @Test fun completedWins() {
        val done = base.copy(done = true, completedAt = "2026-10-13T09:00:00Z")
        val m = TaskMerge.merge(base, base.copy(title = "x"), done)
        assertTrue(m.done)
        assertEquals("2026-10-13T09:00:00Z", m.completedAt)
        assertEquals("x", m.title)
        // completed here, edited there: still done, with the other side's edit
        val m2 = TaskMerge.merge(base, done, base.copy(notes = "luce e gas"))
        assertTrue(m2.done && m2.notes == "luce e gas")
    }

    @Test fun reopenOnOneSideIsHonoured() {
        val b = base.copy(done = true, completedAt = "t")
        val m = TaskMerge.merge(b, b.copy(done = false, completedAt = null), b)
        assertFalse(m.done)
        assertNull(m.completedAt)
    }

    @Test fun labelsMergeAsSets() {
        val m = TaskMerge.merge(base, base.copy(labels = listOf("casa", "urgente")), base.copy(labels = listOf("casa", "bollette", "luce")))
        // phone removed «bollette» and added «urgente»; elsewhere «luce» was added
        assertEquals(setOf("casa", "urgente", "luce"), m.labels.toSet())
    }

    @Test fun notesNeverLoseText() {
        val m = TaskMerge.merge(base, base.copy(notes = "luce, scade il 16"), base.copy(notes = "luce — pagata da Anna?"))
        assertTrue(m.notes.contains("scade il 16") && m.notes.contains("pagata da Anna"))
        val m2 = TaskMerge.merge(base, base.copy(notes = "luce e gas"), base.copy(notes = "luce e gas, 80 €"))
        assertEquals("luce e gas, 80 €", m2.notes, "one contains the other: no duplicate")
    }

    @Test fun noBasePhoneWinsButDoneStays() {
        val m = TaskMerge.merge(null, base.copy(title = "mine"), base.copy(title = "theirs", done = true))
        assertEquals("mine", m.title)
        assertTrue(m.done)
    }
}
