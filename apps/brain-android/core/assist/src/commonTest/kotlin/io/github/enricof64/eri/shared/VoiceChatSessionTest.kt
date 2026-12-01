// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.AudioSystemEvent
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.VoiceAudioKit
import io.github.enricof64.eri.shared.assist.voice.VoiceChatSession
import io.github.enricof64.eri.shared.assist.voice.VoiceOrbMode
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.consumeAsFlow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

private class QuietMic : AudioCapture {
    override fun frames(): Flow<ShortArray> = flow { while (true) { delay(32); emit(ShortArray(512)) } }
}

private class QuietPlayback : AudioPlayback {
    var released = 0
    override fun start(sampleRate: Int) {}
    override fun write(pcm: ByteArray) {}
    override suspend fun drain() {}
    override fun stop() {}
    override fun release() { released++ }
}

private class QuietTransport : AssistTransport {
    private val ch = Channel<AssistFrame>(Channel.UNLIMITED)
    override val incoming: Flow<AssistFrame> = ch.consumeAsFlow()
    override suspend fun send(message: ClientMessage) {}
    override suspend fun sendAudio(pcm: ByteArray) {}
    override suspend fun close() { ch.close() }
}

class VoiceChatSessionTest {
    private class Rig(val scope: kotlinx.coroutines.test.TestScope) {
        val system = MutableSharedFlow<AudioSystemEvent>(extraBufferCapacity = 8)
        var releases = 0
        var granted = true
        val kit = VoiceAudioKit(QuietMic(), EnergyVad(), QuietPlayback(), system, { granted }, { releases++ })
        val session = VoiceChatSession(
            connect = { QuietTransport() },
            hello = ClientMessage.Hello(deviceId = "d", appVersion = "1"),
            kit = kit,
            dispatcher = StandardTestDispatcher(scope.testScheduler),
        )
    }

    @Test fun interruptionHoldsTheOrbIdleAndClosesTheMic() = runTest {
        val r = Rig(this)
        r.session.start(); runCurrent(); advanceTimeBy(100)
        assertTrue(r.session.state.value.voice.micAvailable)
        r.system.emit(AudioSystemEvent.Interrupted); runCurrent()
        val s = r.session.state.value
        assertTrue(s.interrupted); assertEquals(VoiceOrbMode.IDLE, s.orb); assertFalse(s.voice.micAvailable)
        r.system.emit(AudioSystemEvent.Resumed(true)); runCurrent()
        assertFalse(r.session.state.value.interrupted)
        assertTrue(r.session.state.value.voice.micAvailable)
        r.session.end(); runCurrent()
    }

    @Test fun resumingWhileMutedKeepsTheMicOff() = runTest {
        val r = Rig(this)
        r.session.start(); runCurrent()
        r.session.toggleMute(); runCurrent()
        assertFalse(r.session.state.value.voice.micAvailable)
        r.system.emit(AudioSystemEvent.Interrupted); runCurrent()
        r.system.emit(AudioSystemEvent.Resumed(true)); runCurrent()
        assertFalse(r.session.state.value.voice.micAvailable)
        r.session.end(); runCurrent()
    }

    @Test fun deniedPermissionLeavesTheMicOffUntilItChanges() = runTest {
        val r = Rig(this)
        r.granted = false
        r.session.start(); runCurrent()
        assertFalse(r.session.state.value.voice.micAvailable)
        r.granted = true
        r.session.micPermissionChanged(); runCurrent()
        assertTrue(r.session.state.value.voice.micAvailable)
        r.session.end(); runCurrent()
    }

    @Test fun endReleasesTheAudioOnce() = runTest {
        val r = Rig(this)
        r.session.start(); runCurrent()
        r.session.end(); runCurrent()
        r.session.end(); runCurrent()
        assertEquals(1, r.releases)
        assertFalse(r.session.active)
    }
}
