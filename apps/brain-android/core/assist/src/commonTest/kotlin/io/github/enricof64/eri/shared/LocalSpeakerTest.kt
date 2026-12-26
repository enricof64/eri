// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.offline.LocalSpeaker
import io.github.enricof64.eri.shared.assist.voice.offline.TextToSpeech
import io.github.enricof64.eri.shared.assist.voice.offline.TtsChunk
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class LocalSpeakerTest {
    private class Out : AudioPlayback {
        val events = mutableListOf<String>()
        var bytes = 0
        override fun start(sampleRate: Int) { events += "start:$sampleRate" }
        override fun write(pcm: ByteArray) { bytes += pcm.size }
        override suspend fun drain() { events += "drain" }
        override fun stop() { events += "stop" }
    }

    private class Voice(
        override val name: String,
        private val langs: Set<VoiceLang> = VoiceLang.entries.toSet(),
        private val failBeforeAudio: Boolean = false,
        private val failAfterAudio: Boolean = false,
    ) : TextToSpeech {
        override fun supports(lang: VoiceLang) = lang in langs
        override fun synthesize(text: String, lang: VoiceLang): Flow<TtsChunk> = flow {
            if (failBeforeAudio) error("boom")
            emit(TtsChunk(ShortArray(2_205) { 100 }, 22_050))
            if (failAfterAudio) error("half way")
        }
    }

    @Test fun usesTheFirstEngineThatSupportsTheLanguage() = runTest {
        val out = Out()
        val s = LocalSpeaker(listOf(Voice("piper", setOf(VoiceLang.IT)), Voice("system")), out)
        assertEquals("piper", s.say("ciao", VoiceLang.IT))
        assertEquals("system", s.say("hello", VoiceLang.EN))
        assertTrue(out.bytes > 0)
    }

    @Test fun anEngineThatFailsBeforeAudioIsSkippedAndRemembered() = runTest {
        val out = Out()
        val s = LocalSpeaker(listOf(Voice("piper", failBeforeAudio = true), Voice("system")), out)
        assertEquals("system", s.say("ciao", VoiceLang.IT))
        assertEquals("system", s.engineFor(VoiceLang.IT)?.name)
    }

    @Test fun halfWayFailureIsNotRetriedWithAnotherVoice() = runTest {
        val out = Out()
        val s = LocalSpeaker(listOf(Voice("piper", failAfterAudio = true), Voice("system")), out)
        assertEquals("piper", s.say("ciao", VoiceLang.IT))
        assertEquals(1, out.events.count { it.startsWith("start:") })
    }

    @Test fun noEngineMeansTextOnly() = runTest {
        val s = LocalSpeaker(listOf(Voice("piper", setOf(VoiceLang.FR))), Out())
        assertNull(s.say("ciao", VoiceLang.IT))
        assertNull(s.say("   ", VoiceLang.IT))
    }
}
