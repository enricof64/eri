// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.JournalBackend
import io.github.enricof64.eri.brainshell.sections.JournalController
import io.github.enricof64.eri.brainshell.sections.JournalNotice
import io.github.enricof64.eri.brainshell.sections.JournalRecorder
import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.brainshell.sections.PickedAudio
import io.github.enricof64.eri.brainshell.sections.WebSettingsPage
import io.github.enricof64.eri.brainshell.sections.webSettingsLink
import io.github.enricof64.eri.shared.model.JournalAnalysis
import io.github.enricof64.eri.shared.model.JournalAudioResult
import io.github.enricof64.eri.shared.model.JournalDay
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.JournalMetadata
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
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class JournalControllerTest {
    private class Fake : JournalBackend {
        val entries = mutableListOf(JournalEntry("j1", "[2026-11-20] old", JournalMetadata(date = "2026-11-20")))
        var fail: Exception? = null
        var answer: JournalAudioResult? = JournalAudioResult(transcript = "heard", analysis = JournalAnalysis(mood = "calm"), factsStored = 2)
        var sent: Triple<ByteArray, String, String>? = null
        var lastLimit = 0
        override suspend fun journal(limit: Int): List<JournalEntry> { lastLimit = limit; return entries.toList() }
        override suspend fun addJournal(text: String) { fail?.let { throw it }; entries.add(0, JournalEntry("new", text, JournalMetadata(date = "2026-11-26"))) }
        override suspend fun addJournalAudio(bytes: ByteArray, filename: String, mime: String): JournalAudioResult? {
            fail?.let { throw it }
            sent = Triple(bytes, filename, mime)
            entries.add(0, JournalEntry("voice", "heard", JournalMetadata(date = "2026-11-26")))
            return answer
        }
    }

    private class Mic(var allowed: Boolean = true, var bytes: ByteArray? = byteArrayOf(1, 2, 3)) : JournalRecorder {
        var cancelled = 0
        override fun start(onStarted: (Boolean) -> Unit) { onStarted(allowed) }
        override suspend fun stop(): ByteArray? = bytes
        override val fileName: String get() = "diario.m4a"
        override val mime: String get() = "audio/mp4"
        override fun cancel() { cancelled++ }
    }

    @Test fun theEntriesComeGroupedByDayWithTheLongPage() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = JournalController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        val days = assertIs<Load.Loaded<List<JournalDay>>>(c.state.value.days).value
        assertEquals(listOf("2026-11-20"), days.map { it.date })
        assertEquals("old", days[0].entries[0].text)
        assertEquals(120, f.lastLimit)
    }

    @Test fun savingTrimsReloadsAndSaysSo() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = JournalController(f, this)
        c.add("  a good day \n"); testScheduler.advanceUntilIdle()
        assertEquals(JournalNotice.Saved, c.state.value.notice)
        assertEquals(1, c.state.value.savedCount)
        assertFalse(c.state.value.saving)
        assertEquals("a good day", assertIs<Load.Loaded<List<JournalDay>>>(c.state.value.days).value.first().entries.first().text)
    }

    @Test fun aBlankEntryIsNotSent() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = JournalController(f, this)
        c.add("   "); testScheduler.advanceUntilIdle()
        assertNull(c.state.value.notice)
        assertEquals(1, f.entries.size)
    }

    @Test fun aFailureKeepsTheTextOutOfTheCountAndSaysWhy() = runTest(StandardTestDispatcher()) {
        val f = Fake().also { it.fail = BrainApiException(401, "unauthorized", "no") }
        val c = JournalController(f, this)
        c.add("x"); testScheduler.advanceUntilIdle()
        assertEquals(JournalNotice.Failed(ErrorKind.AUTH), c.state.value.notice)
        assertEquals(0, c.state.value.savedCount)
    }

    @Test fun theVoiceEntryRecordsThenSendsOnTheSecondTapWithTheRecordersFile() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val mic = Mic(); val c = JournalController(f, this)
        c.toggleVoice(mic)
        assertTrue(c.state.value.recording)
        c.toggleVoice(mic); testScheduler.advanceUntilIdle()
        assertFalse(c.state.value.recording)
        assertEquals(listOf<Byte>(1, 2, 3), f.sent?.first?.toList())
        assertEquals("diario.m4a", f.sent?.second)
        assertEquals("audio/mp4", f.sent?.third)
        // the server's answer stays on screen until dismissed
        assertEquals("heard", c.state.value.lastVoice?.transcript)
        assertEquals(1, c.state.value.savedCount)
        c.dismissVoice(); assertNull(c.state.value.lastVoice)
    }

    @Test fun aBackendWithoutAnAnswerSaysSavedInstead() = runTest(StandardTestDispatcher()) {
        val f = Fake().also { it.answer = null }; val c = JournalController(f, this)
        c.toggleVoice(Mic()); c.toggleVoice(Mic()); testScheduler.advanceUntilIdle()
        assertNull(c.state.value.lastVoice)
        assertEquals(JournalNotice.Saved, c.state.value.notice)
    }

    @Test fun noMicrophoneSaysSoAndSendsNothing() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = JournalController(f, this)
        c.toggleVoice(Mic(allowed = false)); testScheduler.advanceUntilIdle()
        assertEquals(JournalNotice.MicDenied, c.state.value.notice)
        assertFalse(c.state.value.recording)
        assertNull(f.sent)
    }

    @Test fun anEmptyRecordingIsNotSent() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val mic = Mic(bytes = null); val c = JournalController(f, this)
        c.toggleVoice(mic); c.toggleVoice(mic); testScheduler.advanceUntilIdle()
        assertEquals(JournalNotice.NothingRecorded, c.state.value.notice)
        assertNull(f.sent)
    }

    @Test fun cancelDropsTheRecording() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val mic = Mic(); val c = JournalController(f, this)
        c.toggleVoice(mic); c.cancelVoice(mic); testScheduler.advanceUntilIdle()
        assertFalse(c.state.value.recording)
        assertEquals(1, mic.cancelled)
        assertNull(f.sent)
    }

    @Test fun aFailedUploadIsReportedAsAVoiceFailureAndNotCounted() = runTest(StandardTestDispatcher()) {
        val f = Fake().also { it.fail = BrainApiException(500, "boom", "no") }; val mic = Mic(); val c = JournalController(f, this)
        c.toggleVoice(mic); c.toggleVoice(mic); testScheduler.advanceUntilIdle()
        val n = assertIs<JournalNotice.Failed>(c.state.value.notice)
        assertTrue(n.voice)
        assertEquals(0, c.state.value.savedCount)
        assertFalse(c.state.value.uploading)
    }

    @Test fun aChosenFileIsSentAndAnUnreadableOrHugeOneIsRefused() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = JournalController(f, this)
        c.uploadPicked(PickedAudio(byteArrayOf(9), "note.mp3", "audio/mpeg")); testScheduler.advanceUntilIdle()
        assertEquals("note.mp3", f.sent?.second)
        assertEquals("audio/mpeg", f.sent?.third)
        f.sent = null
        c.uploadPicked(null); assertEquals(JournalNotice.FileBad, c.state.value.notice)
        c.uploadPicked(PickedAudio(ByteArray(0), "x", "audio/mpeg")); assertEquals(JournalNotice.FileBad, c.state.value.notice)
        c.uploadPicked(PickedAudio(ByteArray(JournalController.MAX_AUDIO + 1), "x", "audio/mpeg")); testScheduler.advanceUntilIdle()
        assertNull(f.sent)
    }

    @Test fun anotherProfileStartsFromScratch() = runTest(StandardTestDispatcher()) {
        val f = Fake(); val c = JournalController(f, this)
        c.start(); testScheduler.advanceUntilIdle()
        c.dismissVoice(); f.entries.clear()
        c.reset(); testScheduler.advanceUntilIdle()
        assertEquals(emptyList(), assertIs<Load.Loaded<List<JournalDay>>>(c.state.value.days).value)
    }

    @Test fun webLinksUseTheLegacySectionIdsAndNeedHttps() {
        assertEquals("https://eri.example/?settings=proattivo", webSettingsLink("https://eri.example/", WebSettingsPage.NOTIFICATIONS))
        assertEquals("https://eri.example/?settings=memaccess", webSettingsLink("https://eri.example", WebSettingsPage.MEMORY))
        assertNull(webSettingsLink(null, WebSettingsPage.LINKS))
        assertNull(webSettingsLink("http://192.0.2.1", WebSettingsPage.CHAT))
    }
}
