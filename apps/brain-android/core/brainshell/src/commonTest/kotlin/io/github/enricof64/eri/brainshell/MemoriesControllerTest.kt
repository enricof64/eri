package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.brainshell.sections.Loader
import io.github.enricof64.eri.brainshell.sections.MemoriesController
import io.github.enricof64.eri.brainshell.sections.MemoryBadge
import io.github.enricof64.eri.brainshell.sections.MemoryNotice
import io.github.enricof64.eri.brainshell.sections.MemoryRules
import io.github.enricof64.eri.brainshell.sections.SectionsBackend
import io.github.enricof64.eri.shared.model.CalendarEvent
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

    private class Env(val f: Fake, val list: Loader<List<MemoryItem>>, val c: MemoriesController)

    private fun TestScope.env(f: Fake = Fake()): Env {
        val list = Loader(this) { f.memories("") }
        list.refresh(); testScheduler.advanceUntilIdle()
        return Env(f, list, MemoriesController(f, this, list))
    }

    private fun Env.shown() = assertIs<Load.Loaded<List<MemoryItem>>>(list.state.value).value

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
        assertTrue("update:c:  Key in the drawer " in e.f.calls)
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
}
