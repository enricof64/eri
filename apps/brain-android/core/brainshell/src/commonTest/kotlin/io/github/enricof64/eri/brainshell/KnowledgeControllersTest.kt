// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.BirthdayRules
import io.github.enricof64.eri.brainshell.sections.ContactNotice
import io.github.enricof64.eri.brainshell.sections.ContactsController
import io.github.enricof64.eri.brainshell.sections.FilesController
import io.github.enricof64.eri.brainshell.sections.GraphController
import io.github.enricof64.eri.brainshell.sections.KnowledgeBackend
import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.brainshell.sections.WikiController
import io.github.enricof64.eri.shared.model.Birthdays
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileHit
import io.github.enricof64.eri.shared.model.FileSearch
import io.github.enricof64.eri.shared.model.FileSource
import io.github.enricof64.eri.shared.model.GraphEntity
import io.github.enricof64.eri.shared.model.GraphNode
import io.github.enricof64.eri.shared.model.GraphSearch
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocEntry
import io.github.enricof64.eri.shared.model.WikiDocs
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.shared.model.WikiSearch
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull

@OptIn(ExperimentalCoroutinesApi::class)
class KnowledgeControllersTest {
    private class Fake : KnowledgeBackend {
        val calls = mutableListOf<String>()
        var notesFail = false
        override suspend fun searchFiles(query: String, source: String?, limit: Int): FileSearch {
            calls += "files:$query:$source:$limit"
            return FileSearch(results = listOf(FileHit("d1", "Contract", source ?: "paperless", "u")))
        }
        override suspend fun file(docId: String, userId: String?, source: String?) = FileDoc(docId, "Contract", source, userId, text = "text")
        override suspend fun wikiNotebooks() = listOf(WikiNotebook("n1", "Home"), WikiNotebook("n2", "Work"))
        override suspend fun wikiDocs(notebook: String, path: String): WikiDocs {
            calls += "docs:$notebook:$path"
            return WikiDocs(notebook, path, listOf(WikiDocEntry("x$path", "Sub", path.trimEnd('/') + "/Sub", children = 1)))
        }
        override suspend fun wikiSearch(query: String) = WikiSearch(query)
        override suspend fun wikiDoc(id: String) = WikiDoc(id)
        override suspend fun contacts(query: String, limit: Int) = listOf(ContactSummary("2", completeName = "bob"), ContactSummary("1", completeName = "Alice"))
        override suspend fun contact(id: String) = ContactDetail()
        override suspend fun birthdays(days: Int) = Birthdays()
        override suspend fun addContactNote(id: String, body: String) { if (notesFail) error("no"); calls += "note:$id:$body" }
        override suspend fun graphSearch(query: String, limit: Int) = GraphSearch(results = listOf(GraphNode("A"), GraphNode("B")))
        override suspend fun graphEntity(name: String, limit: Int) = GraphEntity(GraphNode(name))
    }

    @Test fun birthdays_count_the_days_and_wrap_the_year() {
        assertEquals(0L, BirthdayRules.daysToBirthday("1990-11-26", "2026-11-26"))
        assertEquals(1L, BirthdayRules.daysToBirthday("1990-11-27", "2026-11-26"))
        // already passed this year: next year's (27 Oct 2027 is 335 days after 26 Nov 2026)
        assertEquals(335L, BirthdayRules.daysToBirthday("1990-10-27", "2026-11-26"))
        assertEquals(1L, BirthdayRules.daysToBirthday("2000-01-01", "2026-12-31"))
        assertNull(BirthdayRules.daysToBirthday("not a date", "2026-11-26"))
    }

    @Test fun a_leap_day_falls_on_the_28th_in_a_common_year() {
        assertEquals(0L, BirthdayRules.daysToBirthday("2000-02-29", "2027-02-28"))
        assertEquals(1L, BirthdayRules.daysToBirthday("2000-02-29", "2028-02-28"))
    }

    @Test fun files_search_waits_for_two_letters_and_passes_the_source() = runTest {
        val b = Fake(); val c = FilesController(b, TestScope(StandardTestDispatcher(testScheduler)))
        c.setQuery("a"); assertNull(c.state.value.results)
        c.setSource(FileSource.PAPERLESS); c.setQuery("contract"); testScheduler.advanceUntilIdle()
        assertEquals(listOf("files:contract:paperless:25"), b.calls)
        assertIs<Load.Loaded<*>>(c.state.value.results)
        c.open(FileHit("d1", "Contract", "paperless", "u")); testScheduler.advanceUntilIdle()
        assertEquals("text", (c.state.value.doc as Load.Loaded).value.text)
    }

    @Test fun wiki_picks_the_first_notebook_and_goes_up_one_level() = runTest {
        val b = Fake(); val c = WikiController(b, TestScope(StandardTestDispatcher(testScheduler)))
        c.start(); testScheduler.advanceUntilIdle()
        assertEquals("Home", c.state.value.notebook?.name)
        c.enter((c.state.value.docs as Load.Loaded).value.first()); testScheduler.advanceUntilIdle()
        assertEquals(listOf("/", "/Sub"), c.state.value.crumbs.map { it.path })
        assertEquals(true, c.up()); testScheduler.advanceUntilIdle()
        assertEquals(false, c.up())
        // the root was visited before: back to it does not ask again
        assertEquals(listOf("docs:n1:/", "docs:n1:/Sub"), b.calls)
    }

    @Test fun contacts_are_sorted_ignoring_case_and_a_note_says_so() = runTest {
        val b = Fake(); val c = ContactsController(b, TestScope(StandardTestDispatcher(testScheduler))) { "2026-11-26" }
        c.start(); testScheduler.advanceUntilIdle()
        assertEquals(listOf("Alice", "bob"), (c.state.value.list as Load.Loaded).value.map { it.label })
        c.open(ContactSummary("1", completeName = "Alice")); testScheduler.advanceUntilIdle()
        var cleared = false
        c.addNote("  hello ", { cleared = true }); testScheduler.advanceUntilIdle()
        assertEquals(true, cleared)
        assertEquals(ContactNotice.NoteSaved, c.state.value.notice)
        assertEquals("note:1:hello", b.calls.last())
        b.notesFail = true
        c.addNote("x", {}); testScheduler.advanceUntilIdle()
        assertIs<ContactNotice.Failed>(c.state.value.notice)
    }

    @Test fun graph_back_walks_the_trail() = runTest {
        val c = GraphController(Fake(), TestScope(StandardTestDispatcher(testScheduler)))
        c.start(); testScheduler.advanceUntilIdle()
        c.open("A", push = false); c.open("B"); testScheduler.advanceUntilIdle()
        assertEquals(listOf("A", "B"), c.state.value.trail)
        c.back(); testScheduler.advanceUntilIdle()
        assertEquals(listOf("A"), c.state.value.trail)
        c.back(); assertEquals(emptyList(), c.state.value.trail)
    }
}
