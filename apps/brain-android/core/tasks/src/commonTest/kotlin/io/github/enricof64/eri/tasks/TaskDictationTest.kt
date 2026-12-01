// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.dictation.TaskDictation
import io.github.enricof64.eri.tasks.dictation.TaskDictationSource
import io.github.enricof64.eri.tasks.dictation.TaskDictationTools
import io.github.enricof64.eri.tasks.dictation.TaskDictationUi
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

@OptIn(ExperimentalCoroutinesApi::class)
class TaskDictationTest {
    private class Tools(var grant: Boolean = true, var wav: ByteArray? = byteArrayOf(1, 2, 3)) : TaskDictationTools {
        var recording = false
        var cancelled = 0
        override val canDictate get() = true
        override val language: String? get() = "it"
        override fun startRecording(onStarted: (Boolean) -> Unit) { recording = grant; onStarted(grant) }
        override fun stopRecording(): ByteArray? { recording = false; return wav }
        override fun cancelRecording() { recording = false; cancelled++ }
    }

    private fun TestScope.dictation(
        tools: Tools, said: MutableList<String>, offline: Boolean = false, transcribe: suspend (ByteArray, String?) -> String = { _, _ -> " compra il latte " },
        max: Long = 60_000,
    ) = TaskDictation(this, TaskDictationSource(tools, transcribe, { offline }), { said += it }, max)

    @Test fun tapRecordsThenTranscribesIntoTheField() = runTest {
        val tools = Tools(); val said = mutableListOf<String>()
        var lang: String? = null
        val d = dictation(tools, said, transcribe = { _, l -> lang = l; " compra il latte " })
        d.toggle()
        assertEquals(TaskDictationUi.Phase.RECORDING, d.state.value.phase)
        d.toggle()
        testScheduler.advanceUntilIdle()
        assertEquals(listOf("compra il latte"), said)
        assertEquals("it", lang)
        assertEquals(TaskDictationUi(), d.state.value)
    }

    @Test fun deniedMicrophoneIsAnError() = runTest {
        val d = dictation(Tools(grant = false), mutableListOf())
        d.toggle()
        assertEquals(TaskDictationUi.Error.MIC_DENIED, d.state.value.error)
        assertEquals(TaskDictationUi.Phase.IDLE, d.state.value.phase)
    }

    @Test fun nothingRecordedIsNoSpeech() = runTest {
        val said = mutableListOf<String>()
        val d = dictation(Tools(wav = null), said)
        d.toggle(); d.toggle()
        assertEquals(TaskDictationUi.Error.NO_SPEECH, d.state.value.error)
        assertEquals(emptyList(), said)
    }

    @Test fun blankTranscriptIsNoSpeech() = runTest {
        val said = mutableListOf<String>()
        val d = dictation(Tools(), said, transcribe = { _, _ -> "  " })
        d.toggle(); d.toggle(); testScheduler.advanceUntilIdle()
        assertEquals(TaskDictationUi.Error.NO_SPEECH, d.state.value.error)
        assertEquals(emptyList(), said)
    }

    @Test fun offlineDoesNotStartRecording() = runTest {
        val tools = Tools()
        val d = dictation(tools, mutableListOf(), offline = true)
        d.toggle()
        assertEquals(TaskDictationUi.Error.OFFLINE, d.state.value.error)
        assertEquals(false, tools.recording)
    }

    @Test fun serverFailureIsFailedAndKeepsTheFieldUntouched() = runTest {
        val said = mutableListOf<String>()
        val d = dictation(Tools(), said, transcribe = { _, _ -> error("boom") })
        d.toggle(); d.toggle(); testScheduler.advanceUntilIdle()
        assertEquals(TaskDictationUi.Error.FAILED, d.state.value.error)
        assertEquals(emptyList(), said)
        d.clearError()
        assertNull(d.state.value.error)
    }

    @Test fun recordingStopsByItselfAtTheLimit() = runTest {
        val said = mutableListOf<String>()
        val d = dictation(Tools(), said, max = 5_000)
        d.toggle()
        advanceTimeBy(5_001)
        testScheduler.advanceUntilIdle()
        assertEquals(listOf("compra il latte"), said)
    }

    @Test fun cancelThrowsTheRecordingAway() = runTest {
        val tools = Tools(); val said = mutableListOf<String>()
        val d = dictation(tools, said)
        d.toggle(); d.cancel(); testScheduler.advanceUntilIdle()
        assertEquals(1, tools.cancelled)
        assertEquals(TaskDictationUi(), d.state.value)
        assertEquals(emptyList(), said)
    }

    @Test fun insertAddsOneSpace() {
        assertEquals("a b", TaskDictation.insert("a", "b"))
        assertEquals("a b", TaskDictation.insert("a ", "b"))
        assertEquals("b", TaskDictation.insert("", "b"))
    }
}
