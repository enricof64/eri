package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.SqliteNoteStore
import io.github.enricof64.eri.notes.eri.AskEri
import io.github.enricof64.eri.notes.sync.NoteTitles
import io.github.enricof64.eri.notes.ui.Checklists
import io.github.enricof64.eri.notes.ui.snippetOf
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class TextRulesTest {
    @Test fun titlesComeFromTheFirstLine() {
        assertEquals("Trip to Lisbon", NoteTitles.fromContent("\n\n# Trip to **Lisbon**\nbody"))
        assertEquals("bread", NoteTitles.fromContent("- [ ] bread\n- [x] milk"))
        assertEquals("a-b", NoteTitles.fromContent("a/b"))
        assertEquals("", NoteTitles.fromContent("   \n "))
        assertEquals(NoteTitles.MAX + 1, NoteTitles.fromContent("x".repeat(300)).length)
    }

    @Test fun checklistsSplitToggleAndInsert() {
        val text = "Todo\n- [ ] a\n  - [x] b\nend"
        val segs = Checklists.segments(text)
        assertEquals(4, segs.size)
        assertEquals(Checklists.Segment.Check(2, true, "b", 1), segs[2])
        assertEquals("Todo\n- [x] a\n  - [x] b\nend", Checklists.toggle(text, 1))
        assertEquals(text, Checklists.toggle(text, 0))
        assertEquals(text, Checklists.toggle(text, 99))
        assertEquals(1 to 2, Checklists.progress(text))
        assertNull(Checklists.progress("plain"))
        assertEquals("Todo\n- [ ] " to 11, Checklists.insertItem("Todo", 4))
        assertEquals("- [ ] " to 6, Checklists.insertItem("", 0))
    }

    @Test fun ftsQueryIsPrefixAndSafe() {
        assertEquals("\"lisb\"* \"may\"*", SqliteNoteStore.ftsQuery("lisb  may"))
        assertEquals("\"lalbero\"*", SqliteNoteStore.ftsQuery("\"l'albero\"")!!.replace(" ", ""))
        assertNull(SqliteNoteStore.ftsQuery("  \"* ( ) "))
        assertEquals("\"città\"*", SqliteNoteStore.ftsQuery("città"))
    }

    @Test fun askEriDraftCarriesTheNoteAndIsCapped() {
        val d = AskEri.draft("Plan", "Plan\nsteps", "About my note «%1\$s»:", "[cut]")
        assertTrue(d.startsWith("About my note «Plan»:\n\nPlan\nsteps"))
        val long = AskEri.draft("L", "x".repeat(AskEri.MAX_CHARS + 50), "%1\$s", "[cut]")
        assertTrue(long.contains("[cut]"))
        assertTrue(long.length < AskEri.MAX_CHARS + 50)
    }

    @Test fun snippetSkipsTheTitleLine() {
        val n = LocalNote("x", title = "Groceries", content = "# Groceries\n- [ ] bread\n- [x] **milk**", modified = 0)
        assertEquals("bread · milk", snippetOf(n))
    }
}
