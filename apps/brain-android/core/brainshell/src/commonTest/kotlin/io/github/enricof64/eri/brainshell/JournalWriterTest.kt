package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.JournalNotice
import io.github.enricof64.eri.brainshell.sections.JournalWriter
import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.brainshell.sections.Loader
import io.github.enricof64.eri.brainshell.sections.SectionsBackend
import io.github.enricof64.eri.brainshell.sections.WebSettingsPage
import io.github.enricof64.eri.brainshell.sections.webSettingsLink
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.today.ErrorKind
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull

@OptIn(ExperimentalCoroutinesApi::class)
class JournalWriterTest {
    private class Fake : SectionsBackend {
        val entries = mutableListOf(JournalEntry("j1", "old"))
        var fail: Exception? = null
        override suspend fun notifications(before: Double?) = InboxPage()
        override suspend fun unread() = 0
        override suspend fun markRead(id: String) {}
        override suspend fun markAllRead() {}
        override suspend fun memories(query: String): List<MemoryItem> = emptyList()
        override suspend fun calendar(from: String, to: String): List<CalendarEvent> = emptyList()
        override suspend fun journal(): List<JournalEntry> = entries.toList()
        override suspend fun addJournal(text: String) { fail?.let { throw it }; entries.add(0, JournalEntry("new", text)) }
    }

    @Test fun savingTrimsReloadsAndSaysSo() = runTest(StandardTestDispatcher()) {
        val f = Fake()
        val list = Loader(this) { f.journal() }
        val w = JournalWriter(f, this, list)
        w.add("  a good day \n"); testScheduler.advanceUntilIdle()
        assertEquals(JournalNotice.Saved, w.state.value.notice)
        assertEquals(1, w.state.value.savedCount)
        assertFalse(w.state.value.saving)
        assertEquals("a good day", assertIs<Load.Loaded<List<JournalEntry>>>(list.state.value).value.first().memory)
    }

    @Test fun aBlankEntryIsNotSent() = runTest(StandardTestDispatcher()) {
        val f = Fake()
        val w = JournalWriter(f, this, Loader(this) { f.journal() })
        w.add("   "); testScheduler.advanceUntilIdle()
        assertNull(w.state.value.notice)
        assertEquals(1, f.entries.size)
    }

    @Test fun aFailureKeepsTheTextOutOfTheCountAndSaysWhy() = runTest(StandardTestDispatcher()) {
        val f = Fake().also { it.fail = BrainApiException(401, "unauthorized", "no") }
        val w = JournalWriter(f, this, Loader(this) { f.journal() })
        w.add("x"); testScheduler.advanceUntilIdle()
        assertEquals(JournalNotice.Failed(ErrorKind.AUTH), w.state.value.notice)
        assertEquals(0, w.state.value.savedCount)
    }

    @Test fun webLinksUseTheLegacySectionIdsAndNeedHttps() {
        assertEquals("https://eri.example/?settings=proattivo", webSettingsLink("https://eri.example/", WebSettingsPage.NOTIFICATIONS))
        assertEquals("https://eri.example/?settings=memaccess", webSettingsLink("https://eri.example", WebSettingsPage.MEMORY))
        assertNull(webSettingsLink(null, WebSettingsPage.LINKS))
        assertNull(webSettingsLink("http://192.0.2.1", WebSettingsPage.CHAT))
    }
}
