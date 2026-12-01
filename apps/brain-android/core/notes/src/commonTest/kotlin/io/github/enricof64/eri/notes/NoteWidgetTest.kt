// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.NoteWidget
import kotlin.test.Test
import kotlin.test.assertEquals

class NoteWidgetTest {
    private fun n(id: String, title: String, modified: Long, deleted: Boolean = false) =
        LocalNote(localId = id, title = title, content = "body of $id", modified = modified, deleted = deleted)

    @Test fun newestFirstWithoutDeletedOrUntitledAndNoBody() {
        val s = NoteWidget.snapshot(listOf(n("a", "Old", 1), n("b", "New", 9), n("c", "Gone", 20, deleted = true), n("d", "  ", 30), n("e", "Mid", 5)), nowSeconds = 100)
        assertEquals(listOf("b", "e", "a"), s.rows.map { it.id })
        assertEquals(100, s.updatedAt)
    }

    @Test fun capped() {
        assertEquals(2, NoteWidget.snapshot((1..9).map { n("n$it", "t$it", it.toLong()) }, 0, max = 2).rows.size)
    }
}
