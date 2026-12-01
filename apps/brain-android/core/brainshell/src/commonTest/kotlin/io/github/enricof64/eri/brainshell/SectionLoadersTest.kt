// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.AgendaView
import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.brainshell.sections.SectionLoaders
import io.github.enricof64.eri.brainshell.sections.SectionsBackend
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.today.ErrorKind
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class SectionLoadersTest {
    private class Fake : SectionsBackend {
        var fail: Exception? = null
        var notes = listOf(InboxNotification("a", title = "Brief", read = false), InboxNotification("b", title = "Alert", read = false), InboxNotification("c", title = "Old", read = true))
        var unreadCount = 2
        val read = mutableListOf<String>()
        var allRead = 0
        val queries = mutableListOf<String>()
        var range: Pair<String, String>? = null
        override suspend fun notifications(before: Double?): InboxPage { fail?.let { throw it }; return InboxPage(notes, unread = unreadCount) }
        override suspend fun unread(): Int = unreadCount
        override suspend fun markRead(id: String) { read += id }
        override suspend fun markAllRead() { allRead++ }
        override suspend fun memories(query: String): List<MemoryItem> { queries += query; return listOf(MemoryItem("m1", memory = "Likes tea")) }
        override suspend fun calendar(from: String, to: String): List<CalendarEvent> { range = from to to; return emptyList() }
        override suspend fun journal(): List<JournalEntry> = emptyList()
    }

    private fun TestScope.loaders(f: Fake) = SectionLoaders(f, TestScope(StandardTestDispatcher(testScheduler)), todayIso = { "2026-11-16" })

    @Test fun notificationsLoadAndSetTheUnreadCounter() = runTest(StandardTestDispatcher()) {
        val l = loaders(Fake())
        l.notifications.start(); testScheduler.advanceUntilIdle()
        assertEquals(3, assertIs<Load.Loaded<List<InboxNotification>>>(l.notifications.state.value.list).value.size)
        assertEquals(2, l.unread.value)
    }

    @Test fun markingOneReadGreysTheRowLowersTheCounterAndTellsTheServer() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val l = loaders(f)
        l.notifications.start(); testScheduler.advanceUntilIdle()
        l.notifications.markRead("a"); l.notifications.markRead("a"); l.notifications.markRead("c")   // twice, and an already-read one: it counts once
        testScheduler.advanceUntilIdle()
        assertEquals(1, l.unread.value)
        val rows = assertIs<Load.Loaded<List<InboxNotification>>>(l.notifications.state.value.list).value
        assertTrue(rows.first { it.id == "a" }.read)
        assertTrue(rows.first { it.id == "b" }.read.not())
        assertEquals(listOf("a"), f.read)
    }

    @Test fun markAllZeroesTheCounter() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val l = loaders(f)
        l.notifications.start(); testScheduler.advanceUntilIdle()
        l.notifications.markAllRead(); testScheduler.advanceUntilIdle()
        assertEquals(0, l.unread.value); assertEquals(1, f.allRead)
        assertTrue(assertIs<Load.Loaded<List<InboxNotification>>>(l.notifications.state.value.list).value.all { it.read })
    }

    @Test fun aRejectedTokenIsAnAuthFailureAndAFailedReloadKeepsTheOldRowsOffline() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val l = loaders(f)
        f.fail = BrainApiException(401, "unauthorized", "token rejected")
        l.notifications.start(); testScheduler.advanceUntilIdle()
        assertEquals(Load.Failed(ErrorKind.AUTH), l.notifications.state.value.list)
        f.fail = null
        l.notifications.reload(); testScheduler.advanceUntilIdle()
        f.fail = BrainApiException(500, "boom", "server error")
        l.notifications.reload(); testScheduler.advanceUntilIdle()
        val s = l.notifications.state.value
        assertEquals(3, assertIs<Load.Loaded<List<InboxNotification>>>(s.list).value.size); assertTrue(s.offline)
    }

    @Test fun theAgendaAsksForTheWeekOfTodayAndCachesIt() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val l = loaders(f)
        l.agenda.start(); testScheduler.advanceUntilIdle()
        assertEquals("2026-11-16" to "2026-11-23", f.range)
        l.agenda.setView(AgendaView.MONTH); testScheduler.advanceUntilIdle()
        assertEquals("2026-10-26" to "2026-12-07", f.range)
        f.range = null
        l.agenda.setView(AgendaView.WEEK); testScheduler.advanceUntilIdle()
        assertEquals(null, f.range, "the week was cached: no new request")
        l.agenda.shift(1); testScheduler.advanceUntilIdle()
        assertEquals("2026-11-23" to "2026-11-30", f.range)
    }

    @Test fun resetForgetsTheCacheAndTheViewAndLoadsAgain() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val l = loaders(f)
        l.agenda.start(); testScheduler.advanceUntilIdle()
        l.agenda.setView(AgendaView.MONTH); l.agenda.open(CalendarEvent("x", summary = "Open")); testScheduler.advanceUntilIdle()
        f.range = null
        l.agenda.reset(); testScheduler.advanceUntilIdle()
        assertEquals("2026-11-16" to "2026-11-23", f.range, "another profile: a fresh request for the week of today")
        assertEquals(AgendaView.DAY, l.agenda.state.value.view)
        assertEquals(null, l.agenda.state.value.selected)
    }

    @Test fun aPreviewFreezesTheAgendaOnItsEvents() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val l = loaders(f)
        l.agenda.start()                                   // a load is under way when the preview arrives
        l.agenda.preview(listOf(CalendarEvent("p", summary = "Sample")), AgendaView.WEEK); testScheduler.advanceUntilIdle()
        assertEquals(AgendaView.WEEK, l.agenda.state.value.view)
        assertEquals("Sample", assertIs<Load.Loaded<List<CalendarEvent>>>(l.agenda.state.value.events).value.single().summary)
        l.agenda.shift(1); l.agenda.reload(); testScheduler.advanceUntilIdle()
        assertEquals("Sample", assertIs<Load.Loaded<List<CalendarEvent>>>(l.agenda.state.value.events).value.single().summary, "frozen: no request replaces it")
    }

    @Test fun aNewSearchReloadsMemorie() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val l = loaders(f)
        l.memoryActions.start(); testScheduler.advanceUntilIdle()      // opening the tab: query ""
        l.memoryActions.start(); testScheduler.advanceUntilIdle()      // coming back to it: nothing new
        l.memoryActions.setQuery(MemoryQuery(text = "tea")); testScheduler.advanceUntilIdle()
        assertEquals(listOf("", "tea"), f.queries)
    }
}
