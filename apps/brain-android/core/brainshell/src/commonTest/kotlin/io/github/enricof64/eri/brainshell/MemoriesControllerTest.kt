// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.brainshell.sections.MemoriesController
import io.github.enricof64.eri.brainshell.sections.MemoryBadge
import io.github.enricof64.eri.brainshell.sections.MemoryNotice
import io.github.enricof64.eri.brainshell.sections.MemoryRules
import io.github.enricof64.eri.brainshell.sections.MemoriesBackend
import io.github.enricof64.eri.brainshell.sections.SectionsBackend
import io.github.enricof64.eri.brainshell.sections.SectionsMemoriesBackend
import io.github.enricof64.eri.brainshell.sections.twoDecimals
import io.github.enricof64.eri.brainshell.sections.memoryCategoryColor
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Facet
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.MemoryAdd
import io.github.enricof64.eri.shared.model.MemoryFacets
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.ui.theme.DarkPalette
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.MemoryConflict
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenance
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.today.ErrorKind
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class MemoriesControllerTest {
    private class Fake : SectionsBackend {
        var items = mutableListOf(
            MemoryItem("a", memory = "Likes tea", provenance = MemoryProvenance(kind = "conversation", saidBy = "assistant", needsReview = true)),
            MemoryItem("b", memory = "Bill is 29", provenance = MemoryProvenance(kind = "document", needsReview = true, conflicts = listOf(MemoryConflict(docId = "d", memoryValue = "29", documentValue = "34")))),
            MemoryItem("c", memory = "Key under the pot"),
        )
        var fail: Exception? = null
        val calls = mutableListOf<String>()
        override suspend fun notifications(before: Double?) = InboxPage()
        override suspend fun unread() = 0
        override suspend fun markRead(id: String) {}
        override suspend fun markAllRead() {}
        override suspend fun memories(query: String) = items.toList()
        override suspend fun calendar(from: String, to: String): List<CalendarEvent> = emptyList()
        override suspend fun journal(): List<JournalEntry> = emptyList()
        override suspend fun memoryReview() = items.filter { it.provenance?.needsReview == true }
        override suspend fun memory(id: String) = items.first { it.id == id }
        override suspend fun addMemory(text: String) { fail?.let { throw it }; calls += "add:$text"; items.add(0, MemoryItem("n", memory = text)) }
        override suspend fun updateMemory(id: String, text: String) {
            fail?.let { throw it }; calls += "update:$id:$text"
            items[items.indexOfFirst { it.id == id }] = MemoryItem(id, memory = text, provenance = MemoryProvenance(kind = "stated", confirmedAt = "now"))
        }
        override suspend fun confirmMemory(id: String) {
            fail?.let { throw it }; calls += "confirm:$id"
            val i = items.indexOfFirst { it.id == id }
            items[i] = items[i].copy(provenance = items[i].provenance!!.copy(confirmedAt = "now", needsReview = false))
        }
        override suspend fun useDocument(id: String, docId: String?) { calls += "doc:$id:$docId" }
        override suspend fun deleteMemory(id: String) { fail?.let { throw it }; calls += "delete:$id"; items.removeAll { it.id == id } }
    }

    private class Env(val f: Fake, val c: MemoriesController)

    private fun TestScope.env(f: Fake = Fake()): Env {
        val c = MemoriesController(SectionsMemoriesBackend(f), this)
        c.start(); testScheduler.advanceUntilIdle()
        return Env(f, c)
    }

    private fun Env.shown() = assertIs<Load.Loaded<List<MemoryItem>>>(c.state.value.list).value

    @Test fun reviewQueueHasConflictsFirst() = runTest(StandardTestDispatcher()) {
        val e = env()
        e.c.loadReview(); testScheduler.advanceUntilIdle()
        assertEquals(listOf("a", "b"), e.c.state.value.review!!.map { it.id }.sorted())
    }

    @Test fun fixingTextReplacesTheRowAndTheOpenMemory() = runTest(StandardTestDispatcher()) {
        val e = env()
        e.c.select(e.shown().first { it.id == "c" })
        e.c.update(e.shown().first { it.id == "c" }, "  Key in the drawer ")
        testScheduler.advanceUntilIdle()
        assertTrue("update:c:Key in the drawer" in e.f.calls)
        assertEquals("Key in the drawer", e.c.state.value.selected!!.memory.trim())
        assertEquals("Key in the drawer", e.shown().first { it.id == "c" }.memory.trim())
        assertEquals(MemoryNotice.Ok(MemoryNotice.Done.UPDATED), e.c.state.value.notice)
        assertFalse(e.c.state.value.busy)
    }

    @Test fun confirmingTakesItOutOfTheQueue() = runTest(StandardTestDispatcher()) {
        val e = env()
        e.c.loadReview(); testScheduler.advanceUntilIdle()
        e.c.confirm(e.shown().first { it.id == "a" }); testScheduler.advanceUntilIdle()
        assertEquals(listOf("b"), e.c.state.value.review!!.map { it.id })
    }

    @Test fun deletingClosesTheMemoryAndDropsItEverywhere() = runTest(StandardTestDispatcher()) {
        val e = env()
        e.c.loadReview(); testScheduler.advanceUntilIdle()
        val a = e.shown().first { it.id == "a" }
        e.c.select(a); e.c.delete(a); testScheduler.advanceUntilIdle()
        assertNull(e.c.state.value.selected)
        assertEquals(listOf("b", "c"), e.shown().map { it.id })
        assertEquals(listOf("b"), e.c.state.value.review!!.map { it.id })
        assertEquals(MemoryNotice.Ok(MemoryNotice.Done.DELETED), e.c.state.value.notice)
    }

    @Test fun aFailureIsOneKindOfSentenceAndKeepsTheRow() = runTest(StandardTestDispatcher()) {
        val e = env(Fake().also { it.fail = BrainApiException(503, "down", "x") })
        e.c.delete(e.shown().first()); testScheduler.advanceUntilIdle()
        assertEquals(MemoryNotice.Failed(ErrorKind.SERVER), e.c.state.value.notice)
        assertEquals(3, e.shown().size)
        assertFalse(e.c.state.value.busy)
    }

    @Test fun addReloadsTheList() = runTest(StandardTestDispatcher()) {
        val e = env()
        e.c.add("New fact"); testScheduler.advanceUntilIdle()
        assertEquals("New fact", e.shown().first().memory)
    }

    @Test fun badgesAndRules() {
        val conflict = MemoryItem("x", provenance = MemoryProvenance(kind = "document", conflicts = listOf(MemoryConflict())))
        val fromEri = MemoryItem("y", provenance = MemoryProvenance(kind = "conversation", saidBy = "assistant"))
        val confirmed = MemoryItem("z", provenance = MemoryProvenance(kind = "stated", confirmedAt = "2026-11-18"))
        assertEquals(MemoryBadge.CONFLICT, MemoryRules.badge(conflict))
        assertEquals(MemoryBadge.TO_CONFIRM, MemoryRules.badge(fromEri))
        assertEquals(MemoryBadge.CONFIRMED, MemoryRules.badge(confirmed))
        assertNull(MemoryRules.badge(MemoryItem("n")))
        assertTrue(MemoryRules.canConfirm(fromEri)); assertFalse(MemoryRules.canConfirm(confirmed))
        assertFalse(MemoryRules.canSave(MemoryItem("n", memory = "same"), " same "))
        assertFalse(MemoryRules.canSave(MemoryItem("n", memory = "same"), "  "))
        assertTrue(MemoryRules.canSave(MemoryItem("n", memory = "same"), "other"))
    }

    /** What Android's screen reads: filters, facets, «about», the source document. */
    private class Port : MemoriesBackend {
        override val scopeUsers = listOf("enrico", "chiara", "assistant", "jarvis")
        val seen = mutableListOf<String>()
        override suspend fun memories(q: MemoryQuery): List<MemoryItem> { seen += "list:${q.text}|${q.userId}|${q.category}|${q.tag}"; return listOf(MemoryItem("p1", memory = "listed")) }
        override suspend fun about(text: String, userId: String?, limit: Int): List<MemoryItem> { seen += "about:$text|$limit"; return listOf(MemoryItem("p2", memory = "about")) }
        override suspend fun facets(userId: String?) = MemoryFacets(categories = listOf(Facet("finance", 2)))
        override suspend fun review(userId: String?) = listOf(MemoryItem("r1", memory = "needs a look", provenance = MemoryProvenance(needsReview = true)))
        override suspend fun memory(id: String) = MemoryItem(id)
        override suspend fun add(body: MemoryAdd) { seen += "add:${body.text}|${body.category}|${body.userId}" }
        override suspend fun update(id: String, text: String) {}
        override suspend fun confirm(id: String) {}
        override suspend fun useDocument(id: String, docId: String?) {}
        override suspend fun file(docId: String, userId: String?, source: String?) = FileDoc(docId = docId, title = "Contract", text = "The bill is 34 euros")
        override suspend fun delete(id: String) {}
    }

    private fun TestScope.port(p: Port = Port()): Pair<Port, MemoriesController> {
        val c = MemoriesController(p, this)
        c.start(); testScheduler.advanceUntilIdle()
        return p to c
    }

    @Test fun openingLoadsTheListTheChipsAndTheQueueOnce() = runTest(StandardTestDispatcher()) {
        val (p, c) = port()
        assertEquals(listOf("finance"), c.state.value.facets.categories.map { it.name })
        assertEquals(listOf("r1"), c.state.value.review!!.map { it.id })
        c.start(); testScheduler.advanceUntilIdle()                      // the screen comes back: nothing is asked again
        assertEquals(listOf("list:|null|null|null"), p.seen)
    }

    @Test fun theAgentsAreNotPeopleToChoose() = runTest(StandardTestDispatcher()) {
        assertEquals(listOf("enrico", "chiara"), port().second.scopeUsers)
    }

    @Test fun aTextAloneAsksWhatIsKnownAboutItAFilterAsksTheList() = runTest(StandardTestDispatcher()) {
        val (p, c) = port()
        c.setQuery(MemoryQuery(text = "bill", limit = 200)); testScheduler.advanceUntilIdle()
        assertEquals("about", (c.state.value.list as Load.Loaded).value.single().memory)
        c.setQuery(MemoryQuery(text = "bill", category = "finance")); testScheduler.advanceUntilIdle()
        assertEquals("listed", (c.state.value.list as Load.Loaded).value.single().memory)
        assertEquals(listOf("list:|null|null|null", "about:bill|50", "list:bill|null|finance|null"), p.seen)
    }

    @Test fun theReviewIsTheListWhileItsChipIsOn() = runTest(StandardTestDispatcher()) {
        val (_, c) = port()
        c.toggleReview(); testScheduler.advanceUntilIdle()
        assertEquals(listOf("r1"), (c.state.value.list as Load.Loaded).value.map { it.id })
        c.toggleReview(); testScheduler.advanceUntilIdle()
        assertEquals(listOf("p1"), (c.state.value.list as Load.Loaded).value.map { it.id })
    }

    @Test fun theSourceDocumentOpensAndCloses() = runTest(StandardTestDispatcher()) {
        val (_, c) = port()
        c.openDocument(MemoryItem("chat", provenance = MemoryProvenance(kind = "conversation")))
        assertNull(c.state.value.doc)                                      // a chat has no document
        c.openDocument(MemoryItem("d", provenance = MemoryProvenance(kind = "document", docId = "doc1", page = 3))); testScheduler.advanceUntilIdle()
        assertEquals("The bill is 34 euros", (c.state.value.doc as Load.Loaded).value.text)
        assertEquals(3, c.state.value.docPage)
        c.closeDocument()
        assertNull(c.state.value.doc); assertNull(c.state.value.docPage)
    }

    @Test fun aNewMemoryCarriesItsCategoryAndPerson() = runTest(StandardTestDispatcher()) {
        val (p, c) = port()
        c.add(" gate code ", "health", "chiara"); testScheduler.advanceUntilIdle()
        c.add("another", "", null); testScheduler.advanceUntilIdle()
        assertEquals(listOf("add:gate code|health|chiara", "add:another|null|null"), p.seen.filter { it.startsWith("add") })
    }

    @Test fun anotherProfileStartsFromScratch() = runTest(StandardTestDispatcher()) {
        val (_, c) = port()
        c.select(MemoryItem("x")); c.setQuery(MemoryQuery(text = "q", category = "finance")); testScheduler.advanceUntilIdle()
        c.reset(); testScheduler.advanceUntilIdle()
        assertNull(c.state.value.selected); assertEquals("", c.state.value.query.text)
        assertEquals(listOf("p1"), (c.state.value.list as Load.Loaded).value.map { it.id })
    }

    @Test fun aPreviewShowsTheSampleAndLeavesTheRestAlone() = runTest(StandardTestDispatcher()) {
        val (_, c) = port()
        c.preview(listOf(MemoryItem("s", memory = "sample")), MemoryFacets(tags = listOf(Facet("home", 1))))
        assertEquals("sample", (c.state.value.list as Load.Loaded).value.single().memory)
        assertEquals(listOf("home"), c.state.value.facets.tags.map { it.name })
    }

    @Test fun categoryColoursAndScores() {
        assertEquals(DarkPalette.amber, memoryCategoryColor("Finance", DarkPalette))
        assertEquals(DarkPalette.rose, memoryCategoryColor("health", DarkPalette))
        assertEquals(DarkPalette.lilac, memoryCategoryColor("lavoro", DarkPalette))
        assertEquals(DarkPalette.aqua, memoryCategoryColor("homelab", DarkPalette))
        assertEquals(DarkPalette.t3, memoryCategoryColor("misc", DarkPalette))
        assertEquals(DarkPalette.t3, memoryCategoryColor(null, DarkPalette))
        assertEquals("0.85", twoDecimals(0.853)); assertEquals("1.00", twoDecimals(1.0)); assertEquals("0.05", twoDecimals(0.05)); assertEquals("-0.50", twoDecimals(-0.5))
    }
}
