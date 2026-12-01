// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.push

import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.widget.NotesWidgetRows
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class NotesPushLogicTest {
    @Test fun links() {
        assertEquals(NoteLink(), NoteLink.parse("brain://notes"))
        assertEquals(NoteLink(), NoteLink.parse("brain://notes/"))
        assertEquals(NoteLink(42), NoteLink.parse("brain://notes/note/42"))
        assertEquals(NoteLink(42), NoteLink.parse("brain://notes/note/42/?from=push"))
        assertNull(NoteLink.parse("brain://notes/note/abc"))
        assertNull(NoteLink.parse("brain://notes/note/-3"))
        assertNull(NoteLink.parse("brain://tasks/list/x"))
        assertNull(NoteLink.parse("https://example.org/notes"))
        assertNull(NoteLink.parse(null))
    }

    @Test fun actions() {
        assertEquals(NotesPushAction.REFRESH, NotesPushAction.of("refresh"))
        assertEquals(NotesPushAction.NOTIFY, NotesPushAction.of("assist"))
        assertEquals(NotesPushAction.NOTIFY, NotesPushAction.of("test"))
    }

    @Test fun widgetRowsFavouritesFirstThenLatest() {
        fun n(id: String, mod: Long, fav: Boolean = false, deleted: Boolean = false, title: String = id) =
            LocalNote(localId = id, title = title, content = "", favorite = fav, modified = mod, deleted = deleted)
        val rows = NotesWidgetRows.pick(listOf(n("a", 1), n("b", 5), n("c", 3, fav = true), n("d", 9, deleted = true), n("e", 4, title = " ")),
            untitled = "Untitled")
        assertEquals(listOf("c", "b", "e", "a"), rows.map { it.localId })
        assertEquals("Untitled", rows[2].title)
        assertEquals(2, NotesWidgetRows.pick(listOf(n("a", 1), n("b", 2), n("c", 3)), "U", max = 2).size)
    }
}
