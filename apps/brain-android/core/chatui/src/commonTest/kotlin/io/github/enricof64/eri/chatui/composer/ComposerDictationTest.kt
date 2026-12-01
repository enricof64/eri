// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

@OptIn(ExperimentalCoroutinesApi::class)
class ComposerDictationTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private class FakeTools(var grant: Boolean = true, var wav: ByteArray? = ByteArray(100)) : ComposerTools {
        var recording = false
        var cancelled = 0
        override val canDictate get() = true
        override val language: String? = "it"
        override fun startRecording(onStarted: (Boolean) -> Unit) { recording = grant; onStarted(grant) }
        override fun stopRecording(): ByteArray? { recording = false; return wav }
        override fun cancelRecording() { recording = false; cancelled++ }
    }

    private fun TestScope.dictation(tools: ComposerTools, offline: Boolean = false, say: suspend (ByteArray, String?) -> String = { _, _ -> "hello" }) =
        ComposerDictation(scope, tools, transcribe = say, isOffline = { offline })

    @Test fun tapRecordsThenTranscribesIntoTheField() = runTest {
        val tools = FakeTools()
        var lang: String? = null
        val d = dictation(tools, say = { _, l -> lang = l; "  buy milk " })
        val got = mutableListOf<String>()
        scope.launch { d.texts.toList(got) }
        advanceUntilIdle()
        d.toggle()
        assertEquals(DictationUi.Phase.RECORDING, d.state.value.phase)
        d.toggle()
        assertEquals(DictationUi.Phase.TRANSCRIBING, d.state.value.phase)
        advanceUntilIdle()
        assertEquals(DictationUi(), d.state.value)
        assertEquals(listOf("buy milk"), got)
        assertEquals("it", lang)
    }

    @Test fun deniedMicrophoneSaysSo() = runTest {
        val d = dictation(FakeTools(grant = false))
        d.toggle()
        assertEquals(DictationUi(error = DictationUi.Error.MIC_DENIED), d.state.value)
        d.clearError()
        assertNull(d.state.value.error)
    }

    @Test fun emptyRecordingOrBlankTextIsNoSpeech() = runTest {
        val a = dictation(FakeTools(wav = null)); a.toggle(); a.toggle()
        assertEquals(DictationUi.Error.NO_SPEECH, a.state.value.error)
        val b = dictation(FakeTools(), say = { _, _ -> "   " }); b.toggle(); b.toggle(); advanceUntilIdle()
        assertEquals(DictationUi.Error.NO_SPEECH, b.state.value.error)
    }

    @Test fun serverFailureIsOfflineOrFailed() = runTest {
        val a = dictation(FakeTools(), offline = true, say = { _, _ -> error("down") }); a.toggle(); a.toggle(); advanceUntilIdle()
        assertEquals(DictationUi.Error.OFFLINE, a.state.value.error)
        val b = dictation(FakeTools(), offline = false, say = { _, _ -> error("500") }); b.toggle(); b.toggle(); advanceUntilIdle()
        assertEquals(DictationUi.Error.FAILED, b.state.value.error)
    }

    @Test fun cancelThrowsTheRecordingAway() = runTest {
        val tools = FakeTools()
        val d = dictation(tools)
        val got = mutableListOf<String>()
        scope.launch { d.texts.toList(got) }
        d.toggle()
        d.cancel()
        advanceUntilIdle()
        assertEquals(1, tools.cancelled)
        assertEquals(DictationUi(), d.state.value)
        assertEquals(emptyList(), got)
    }

    @Test fun cancelDuringTranscriptionDropsTheText() = runTest {
        val d = dictation(FakeTools(), say = { _, _ -> kotlinx.coroutines.delay(5_000); "late" })
        val got = mutableListOf<String>()
        scope.launch { d.texts.toList(got) }
        d.toggle(); d.toggle()
        advanceTimeBy(1_000)
        d.cancel()
        advanceUntilIdle()
        assertEquals(emptyList(), got)
        assertEquals(DictationUi(), d.state.value)
    }

    @Test fun recordingStopsByItselfAtTheLimit() = runTest {
        val d = ComposerDictation(scope, FakeTools(), transcribe = { _, _ -> "ok" }, maxRecordingMs = 10_000)
        val got = mutableListOf<String>()
        scope.launch { d.texts.toList(got) }
        d.toggle()
        advanceTimeBy(9_000)
        assertEquals(DictationUi.Phase.RECORDING, d.state.value.phase)
        advanceUntilIdle()
        assertEquals(listOf("ok"), got)
    }

    @Test fun insertPutsOneSpaceBetween() {
        assertEquals("hi", ComposerDictation.insert("", "hi"))
        assertEquals("a hi", ComposerDictation.insert("a", "hi"))
        assertEquals("a hi", ComposerDictation.insert("a ", "hi"))
        assertEquals("a\nhi", ComposerDictation.insert("a\n", "hi"))
    }
}
