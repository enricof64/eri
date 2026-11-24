package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.JournalNotice
import io.github.enricof64.eri.brainshell.sections.JournalRecorder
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
        var audio: ByteArray? = null
        override suspend fun addJournalAudio(audio: ByteArray) { fail?.let { throw it }; this.audio = audio; entries.add(0, JournalEntry("voice", "heard")) }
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

    private class Mic(var allowed: Boolean = true, var wav: ByteArray? = byteArrayOf(1, 2, 3)) : JournalRecorder {
        var started = 0
        override fun start(onStarted: (Boolean) -> Unit) { started++; onStarted(allowed) }
        override fun stop(): ByteArray? = wav
    }

    @Test fun theVoiceEntryRecordsThenSendsOnTheSecondTap() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val mic = Mic()
        val w = JournalWriter(f, this, Loader(this) { f.journal() }, mic)
        assertEquals(true, w.canRecord)
        w.toggleVoice()
        assertEquals(true, w.state.value.recording)
        w.toggleVoice(); testScheduler.advanceUntilIdle()
        assertEquals(false, w.state.value.recording)
        assertEquals(listOf<Byte>(1, 2, 3), f.audio?.toList())
        assertEquals(JournalNotice.Saved, w.state.value.notice)
        assertEquals(1, w.state.value.savedCount)
    }

    @Test fun noMicrophoneSaysSoAndSendsNothing() = runTest(StandardTestDispatcher()) {
        val f = Fake()
        val w = JournalWriter(f, this, Loader(this) { f.journal() }, Mic(allowed = false))
        w.toggleVoice(); testScheduler.advanceUntilIdle()
        assertEquals(JournalNotice.MicDenied, w.state.value.notice)
        assertEquals(false, w.state.value.recording)
        assertNull(f.audio)
    }

    @Test fun anEmptyRecordingIsNotSent() = runTest(StandardTestDispatcher()) {
        val f = Fake()
        val w = JournalWriter(f, this, Loader(this) { f.journal() }, Mic(wav = null))
        w.toggleVoice(); w.toggleVoice(); testScheduler.advanceUntilIdle()
        assertEquals(JournalNotice.NothingRecorded, w.state.value.notice)
        assertNull(f.audio)
    }

    @Test fun withoutARecorderThereIsNoVoiceEntry() = runTest(StandardTestDispatcher()) {
        val f = Fake()
        val w = JournalWriter(f, this, Loader(this) { f.journal() })
        assertEquals(false, w.canRecord)
        w.toggleVoice(); assertEquals(false, w.state.value.recording)
    }

    @Test fun aFailedUploadIsReportedAndNotCounted() = runTest(StandardTestDispatcher()) {
        val f = Fake().also { it.fail = BrainApiException(500, "boom", "no") }
        val w = JournalWriter(f, this, Loader(this) { f.journal() }, Mic())
        w.toggleVoice(); w.toggleVoice(); testScheduler.advanceUntilIdle()
        assertEquals(true, w.state.value.notice is JournalNotice.Failed)
        assertEquals(0, w.state.value.savedCount)
    }

    @Test fun webLinksUseTheLegacySectionIdsAndNeedHttps() {
        assertEquals("https://eri.example/?settings=proattivo", webSettingsLink("https://eri.example/", WebSettingsPage.NOTIFICATIONS))
        assertEquals("https://eri.example/?settings=memaccess", webSettingsLink("https://eri.example", WebSettingsPage.MEMORY))
        assertNull(webSettingsLink(null, WebSettingsPage.LINKS))
        assertNull(webSettingsLink("http://192.0.2.1", WebSettingsPage.CHAT))
    }
}
