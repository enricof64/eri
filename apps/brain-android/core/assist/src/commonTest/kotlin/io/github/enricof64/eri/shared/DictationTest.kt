// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.DictationConfig
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationMerge
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import io.github.enricof64.eri.shared.assist.voice.DictationUnavailableException
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.LiveDictation
import io.github.enricof64.eri.shared.assist.voice.LiveDictationOpener
import io.github.enricof64.eri.shared.assist.voice.ServerLiveDictation
import io.github.enricof64.eri.shared.net.LiveSttChannel
import io.github.enricof64.eri.shared.net.LiveSttEvent
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import io.github.enricof64.eri.shared.assist.voice.Pcm
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

private val DICT_VOICE = ShortArray(512) { if (it % 2 == 0) 8000 else -8000 }
private val DICT_QUIET = ShortArray(512)

/** A microphone that follows a script over virtual time (one 32 ms frame at a time). */
private class DictationMic(private val speech: (Long) -> Boolean, private val now: () -> Long, private val fail: Boolean = false) : AudioCapture {
    var open = false
    override fun frames(): Flow<ShortArray> = flow {
        if (fail) throw IllegalStateException("busy")
        open = true
        try {
            while (true) {
                delay(32)
                emit(if (speech(now())) DICT_VOICE.copyOf() else DICT_QUIET.copyOf())
            }
        } finally {
            open = false
        }
    }
}

private class DRig(
    test: TestScope,
    speech: (Long) -> Boolean,
    var stt: suspend (ShortArray) -> String = { "ciao mondo" },
    failMic: Boolean = false,
    live: LiveDictationOpener? = null,
) {
    val mic = DictationMic(speech, { test.testScheduler.currentTime }, failMic)
    val texts = mutableListOf<String>()
    var heardSamples = 0
    var sttCalls = 0
    val session = DictationSession(
        scope = test.backgroundScope,
        capture = mic,
        vad = EnergyVad(),
        transcribe = { pcm, _ -> heardSamples = pcm.size; sttCalls++; stt(pcm) },
        onText = { texts += it },
        config = DictationConfig(startTimeoutMs = 3_000, endSilenceMs = 1_000),
        live = live,
    )
    val phase get() = session.state.value.phase
}

class DictationTest {
    @Test fun aPauseEndsTheDictationAndTheTextComesBack() = runTest {
        val r = DRig(this, { t -> t in 600..2_000 })
        r.session.toggle()
        runCurrent()
        assertEquals(DictationPhase.RECORDING, r.phase)
        advanceTimeBy(1_000)
        assertTrue(r.session.state.value.heardSpeech)
        assertTrue(r.session.state.value.level > 0.5f, "live level for the meter")
        // 2.0 s of voice end + 1.0 s of silence
        advanceTimeBy(2_200)
        runCurrent()
        assertFalse(r.mic.open, "the mic closes by itself after the pause")
        assertEquals(listOf("ciao mondo"), r.texts)
        assertEquals(DictationPhase.IDLE, r.phase)
        assertNull(r.session.state.value.error)
        // only the pre-roll is kept before the speech, not the whole wait
        assertTrue(r.heardSamples < 16 * (2_000 + 1_100), "samples: ${r.heardSamples}")
        assertTrue(r.heardSamples > 16 * 1_400)
    }

    @Test fun aTapStopsAndTranscribesWhatWasSaid() = runTest {
        val gate = CompletableDeferred<Unit>()
        val r = DRig(this, { t -> t >= 300 }, stt = { gate.await(); "fino a qui" })
        r.session.toggle()
        advanceTimeBy(1_500)
        r.session.toggle()  // tap = stop
        runCurrent()
        assertEquals(DictationPhase.TRANSCRIBING, r.phase)
        assertFalse(r.mic.open)
        r.session.toggle()  // a tap while transcribing does nothing
        runCurrent()
        gate.complete(Unit)
        runCurrent()
        assertEquals(listOf("fino a qui"), r.texts)
        assertEquals(DictationPhase.IDLE, r.phase)
    }

    @Test fun silenceTimesOutWithNoSpeech() = runTest {
        val r = DRig(this, { false })
        r.session.toggle()
        advanceTimeBy(3_200)
        runCurrent()
        assertEquals(DictationPhase.IDLE, r.phase)
        assertEquals(DictationError.NO_SPEECH, r.session.state.value.error)
        assertTrue(r.texts.isEmpty())
        r.session.clearError()
        runCurrent()
        assertNull(r.session.state.value.error)
    }

    @Test fun offlineWithoutLocalSttSaysSo() = runTest {
        val r = DRig(this, { t -> t in 100..800 }, stt = { throw DictationUnavailableException() })
        r.session.toggle()
        advanceTimeBy(2_500)
        runCurrent()
        assertEquals(DictationError.OFFLINE, r.session.state.value.error)
        assertTrue(r.texts.isEmpty())
    }

    @Test fun sttFailureAndMicFailureAreErrors() = runTest {
        val r = DRig(this, { t -> t in 100..800 }, stt = { error("boom") })
        r.session.toggle()
        advanceTimeBy(2_500)
        runCurrent()
        assertEquals(DictationError.FAILED, r.session.state.value.error)

        val m = DRig(this, { true }, failMic = true)
        m.session.toggle()
        runCurrent()
        assertEquals(DictationError.MIC, m.session.state.value.error)
        assertEquals(DictationPhase.IDLE, m.phase)
    }

    @Test fun cancelDropsTheRecording() = runTest {
        val r = DRig(this, { t -> t >= 100 })
        r.session.toggle()
        advanceTimeBy(1_000)
        r.session.cancel()
        advanceTimeBy(5_000)
        runCurrent()
        assertTrue(r.texts.isEmpty())
        assertEquals(DictationPhase.IDLE, r.phase)
        assertFalse(r.mic.open)
    }

    @Test fun dictatedTextIsAppendedNotSent() {
        assertEquals("ciao", DictationSession.insert("", " ciao "))
        assertEquals("Scrivi a Bianca ciao", DictationSession.insert("Scrivi a Bianca", "ciao"))
        assertEquals("riga\nciao", DictationSession.insert("riga\n", "ciao"))
        assertEquals("già scritto", DictationSession.insert("già scritto", "  "))
    }

    @Test fun wavHeaderIsWhatTheSttExpects() {
        val wav = Pcm.toWav(shortArrayOf(1, -1, 2), 16_000)
        assertEquals(44 + 6, wav.size)
        assertEquals("RIFF", wav.copyOfRange(0, 4).decodeToString())
        assertEquals("WAVE", wav.copyOfRange(8, 12).decodeToString())
        assertEquals("data", wav.copyOfRange(36, 40).decodeToString())
        fun le32(o: Int) = (0 until 4).sumOf { (wav[o + it].toInt() and 0xFF) shl (8 * it) }
        assertEquals(16_000, le32(24))
        assertEquals(6, le32(40))
        assertEquals(listOf<Short>(1, -1, 2), Pcm.toShorts(wav.copyOfRange(44, wav.size)).toList())
    }
}

/** A live stream that records what it got; [final] is its answer at the end (throws = broken). */
private class FakeLive(var final: suspend () -> String = { "testo definitivo" }) : LiveDictation {
    var samples = 0
    var cancelled = false
    var partial: ((String) -> Unit)? = null
    override suspend fun send(pcm: ShortArray) { samples += pcm.size }
    override suspend fun finish(): String = final()
    override fun cancel() { cancelled = true }
    val opener: LiveDictationOpener = { _, onPartial -> partial = onPartial; this }
}

class LiveDictationTest {
    @Test fun partialsShowWhileSpeakingAndTheLiveFinalReplacesThem() = runTest {
        val live = FakeLive()
        val r = DRig(this, { t -> t in 300..2_000 }, live = live.opener)
        r.session.toggle()
        advanceTimeBy(1_000)
        live.partial!!("scrivi a")
        runCurrent()
        assertEquals("scrivi a", r.session.state.value.partial, "tentative text while recording")
        assertTrue(r.texts.isEmpty(), "a partial never goes into the field")
        advanceTimeBy(500)
        live.partial!!("scrivi a Bianca")
        advanceTimeBy(500)
        assertEquals("scrivi a Bianca", r.session.state.value.partial)
        advanceTimeBy(2_000)
        runCurrent()
        assertEquals(listOf("testo definitivo"), r.texts)
        assertEquals("", r.session.state.value.partial)
        assertEquals(DictationPhase.IDLE, r.phase)
        assertEquals(0, r.sttCalls, "the live final makes the upload unnecessary")
    }

    @Test fun theLiveStreamGetsExactlyTheAudioTheFallbackWould() = runTest {
        val live = FakeLive(final = { error("stream gone") })
        val r = DRig(this, { t -> t in 600..2_000 }, live = live.opener)
        r.session.toggle()
        advanceTimeBy(4_000)
        runCurrent()
        assertEquals(1, r.sttCalls, "broken stream: the recorded audio is transcribed instead")
        assertEquals(r.heardSamples, live.samples)
        assertEquals(listOf("ciao mondo"), r.texts)
    }

    @Test fun offlineFallbackIsTheOnDeviceText() = runTest {
        // the live stream breaks and the fallback (server POST or the phone) answers
        val live = FakeLive(final = { error("network") })
        val r = DRig(this, { t -> t in 300..1_500 }, stt = { "dal telefono" }, live = live.opener)
        r.session.toggle()
        advanceTimeBy(800)
        live.partial!!("dal tele")
        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(listOf("dal telefono"), r.texts)
        assertEquals("", r.session.state.value.partial)
    }

    @Test fun nothingReachableKeepsTheLastPartial() = runTest {
        val live = FakeLive(final = { error("network") })
        val r = DRig(this, { t -> t in 300..1_500 }, stt = { throw DictationUnavailableException() }, live = live.opener)
        r.session.toggle()
        advanceTimeBy(800)
        live.partial!!("quello che hai visto")
        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(listOf("quello che hai visto"), r.texts)
        assertNull(r.session.state.value.error)
    }

    @Test fun noLiveStreamBehavesAsBefore() = runTest {
        val r = DRig(this, { t -> t in 300..1_500 }, live = { _, _ -> null })
        r.session.toggle()
        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(listOf("ciao mondo"), r.texts)
        assertEquals("", r.session.state.value.partial)
    }

    @Test fun partialsAreThrottled() = runTest {
        val live = FakeLive()
        val r = DRig(this, { t -> t >= 100 }, live = live.opener)
        val seen = mutableListOf<String>()
        backgroundScope.launch { r.session.state.collect { if (it.partial.isNotEmpty() && seen.lastOrNull() != it.partial) seen += it.partial } }
        r.session.toggle()
        advanceTimeBy(500)
        for (i in 1..10) { live.partial!!("p$i"); advanceTimeBy(40) }   // 10 partials in 400 ms
        advanceTimeBy(1_000)
        assertTrue(seen.size <= 3, "at most leading + trailing in the window: $seen")
        assertEquals("p10", seen.last(), "the latest text always lands")
        r.session.cancel()
        runCurrent()
        assertTrue(live.cancelled)
        assertEquals("", r.session.state.value.partial)
    }

    @Test fun mergeOrder() {
        assertEquals("server", DictationMerge.final("server", "telefono", "parziale"))
        assertEquals("telefono", DictationMerge.final(null, "telefono", "parziale"))
        assertEquals("parziale", DictationMerge.final(null, null, " parziale "))
        assertNull(DictationMerge.final(null, null, "  "))
        assertEquals("", DictationMerge.final("", null, "parziale"), "an empty final means no speech, not the partial")
    }
}

private class FakeChannel : LiveSttChannel {
    val events = Channel<LiveSttEvent?>(Channel.UNLIMITED)
    var bytes = 0
    var ended = false
    var closed = false
    override suspend fun next(): LiveSttEvent? = events.receive()
    override suspend fun sendPcm(pcm: ByteArray) { bytes += pcm.size }
    override suspend fun end() { ended = true }
    override suspend fun close() { closed = true }
}

class ServerLiveDictationTest {
    @Test fun partialsThenTheFinal() = runTest {
        val ch = FakeChannel()
        val partials = mutableListOf<String>()
        val live = ServerLiveDictation(ch, backgroundScope) { partials += it }
        live.send(ShortArray(160))
        assertEquals(320, ch.bytes)
        ch.events.send(LiveSttEvent.Partial("scrivi"))
        ch.events.send(LiveSttEvent.Partial(" "))
        runCurrent()
        val f = async { live.finish() }
        runCurrent()
        assertTrue(ch.ended)
        ch.events.send(LiveSttEvent.Final("Scrivi a Bianca"))
        runCurrent()
        assertEquals("Scrivi a Bianca", f.await())
        assertEquals(listOf("scrivi"), partials)
    }

    @Test fun aSocketClosedBeforeTheFinalFails() = runTest {
        val ch = FakeChannel()
        val live = ServerLiveDictation(ch, backgroundScope) {}
        val f = async { runCatching { live.finish() } }
        ch.events.send(null)
        runCurrent()
        assertTrue(f.await().isFailure)
        val ch2 = FakeChannel()
        val live2 = ServerLiveDictation(ch2, backgroundScope) {}
        val f2 = async { runCatching { live2.finish() } }
        ch2.events.send(LiveSttEvent.Error("stt.unreachable", ""))
        runCurrent()
        assertTrue(f2.await().isFailure)
        live2.cancel()
        runCurrent()
        assertTrue(ch2.closed)
    }

    @Test fun anOpenerThatHangsGivesUp() = runTest {
        val opener = ServerLiveDictation.opener(backgroundScope, connectTimeoutMs = 1_000) { delay(60_000); FakeChannel() }
        assertNull(opener(16_000) {})
    }
}
