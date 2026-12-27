// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.RECONNECTING_STATUS
import io.github.enricof64.eri.shared.assist.voice.VoiceConfig
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.consumeAsFlow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The connection to ERI drops while nothing is in flight (14/10: a deploy
 * restarted brain-assist while the pill listened, and the pill showed
 * «Connessione con ERI persa»): the session gets it back by itself, a request
 * made meanwhile waits for the server, then goes the phone's way.
 */
class ReconnectSessionTest {

    private class Link(val name: String) : AssistTransport {
        val toClient = Channel<AssistFrame>(Channel.UNLIMITED)
        val sent = mutableListOf<ClientMessage>()
        var audioBytes = 0
        override val incoming: Flow<AssistFrame> = toClient.consumeAsFlow()
        override suspend fun send(message: ClientMessage) { sent += message }
        override suspend fun sendAudio(pcm: ByteArray) { audioBytes += pcm.size }
        override suspend fun close() { toClient.close() }
        fun server(m: ServerMessage) { toClient.trySend(AssistFrame.Message(WsCodec.decodeServer(WsCodec.encodeServer(m)))) }
        fun drop() = toClient.close()
        inline fun <reified T : ClientMessage> all(): List<T> = sent.filterIsInstance<T>()
    }

    private class Playback : AudioPlayback {
        override fun start(sampleRate: Int) {}
        override fun write(pcm: ByteArray) {}
        override suspend fun drain() {}
        override fun stop() {}
    }

    private val speech = ShortArray(512) { if (it % 2 == 0) 8000 else -8000 }

    /**
     * [connect]: the session's normal path (in the Assist: server, else the phone);
     * [reconnect]: the server only. Both get the virtual time and return a link or throw.
     */
    private inner class Rig(
        val test: TestScope,
        talk: (Long) -> Boolean,
        connect: (Long) -> Link,
        reconnect: ((Long) -> Link)? = null,
    ) {
        var connects = 0
        var reconnects = 0
        var micActive = false
        val events = mutableListOf<VoiceEvent.TurnCompleted>()
        private val mic = object : AudioCapture {
            override fun frames(): Flow<ShortArray> = flow {
                while (true) {
                    delay(32)
                    emit(if (talk(test.testScheduler.currentTime)) speech.copyOf() else ShortArray(512))
                }
            }
        }
        val session = AssistVoiceSession(
            scope = test.backgroundScope,
            connect = { connects++; connect(test.testScheduler.currentTime) },
            hello = ClientMessage.Hello("test", "dev"),
            capture = mic,
            vad = EnergyVad(),
            playback = Playback(),
            clock = { test.testScheduler.currentTime },
            onMicActive = { micActive = it },
            reconnect = reconnect?.let { f -> { _ -> reconnects++; f(test.testScheduler.currentTime) } },
        )
        init { test.backgroundScope.launch { session.events.collect { if (it is VoiceEvent.TurnCompleted) events += it } } }
        val state get() = session.state.value
    }

    @Test fun dropAtRestReconnectsQuietlyAndKeepsListening() = runTest {
        val first = Link("first")
        val second = Link("second")
        var calls = 0
        // the server is back on the third attempt
        val r = Rig(this, { false }, connect = { calls++; if (calls == 1) first else if (calls < 4) error("connection refused") else second })
        r.session.start()
        runCurrent()
        assertEquals(VoicePhase.LISTENING, r.state.phase)
        advanceTimeBy(1_000)
        first.drop()
        runCurrent()
        // no error, no error cue: the microphone stays open
        assertEquals(VoicePhase.LISTENING, r.state.phase)
        assertNull(r.state.error)
        assertTrue(r.state.reconnecting)
        assertTrue(!r.state.connected)
        assertTrue(r.micActive)
        advanceTimeBy(2_000)
        assertEquals(4, r.connects)
        assertTrue(r.state.connected)
        assertTrue(!r.state.reconnecting)
        assertNull(r.state.error)
        // the server session is resumed where possible
        second.server(ServerMessage.Ready(sessionId = "s2", profile = null, serverVersion = "x"))
        runCurrent()
        assertEquals(VoicePhase.LISTENING, r.state.phase)
    }

    @Test fun aRequestMadeWhileReconnectingReachesTheServerWhenItIsBack() = runTest {
        val first = Link("first")
        val second = Link("second")
        var calls = 0
        // dropped at 0.2 s; the server answers again from 3.0 s; the user talks 0.5-1.5 s
        val r = Rig(
            this, { t -> t in 500..1500 },
            connect = { now -> calls++; if (calls == 1) first else if (now < 3_000) error("502") else second },
        )
        r.session.start()
        runCurrent()
        advanceTimeBy(200)
        first.drop()
        runCurrent()
        advanceTimeBy(2_300) // the turn closed at ~2.2 s
        assertEquals(VoicePhase.THINKING, r.state.phase)
        assertEquals(RECONNECTING_STATUS, r.state.status)
        assertTrue(first.all<ClientMessage.AudioStart>().isEmpty())
        advanceTimeBy(2_000)
        // the waiting turn went out on the new connection, whole
        val start = second.all<ClientMessage.AudioStart>().single()
        val end = second.all<ClientMessage.AudioEnd>().single()
        assertEquals(start.turnId, end.turnId)
        assertTrue(second.audioBytes >= 32_000, "audio: ${second.audioBytes}")
        assertTrue(second.sent.indexOf(start) < second.sent.indexOf(end))
        assertNull(r.state.status)
        second.server(ServerMessage.Transcript(start.turnId, "Che ore sono?", final = true))
        second.server(ServerMessage.TextDone(start.turnId, "Sono le dodici."))
        second.server(ServerMessage.Done(start.turnId, expectFollowup = false))
        runCurrent()
        val e = r.events.single()
        assertEquals("Sono le dodici.", e.answer)
        assertNull(e.error)
    }

    @Test fun aWaitingRequestGoesThePhonesWayWhenTheServerStaysDown() = runTest {
        val first = Link("first")
        val phone = Link("phone")
        var calls = 0
        val r = Rig(
            this, { t -> t in 500..1500 },
            // the normal path: the server at first, then (server down) the phone's transport
            connect = { calls++; if (calls == 1) first else phone },
            // the server alone: down for the whole test
            reconnect = { error("502") },
        )
        r.session.start()
        runCurrent()
        advanceTimeBy(200)
        first.drop()
        runCurrent()
        advanceTimeBy(2_300) // turn closed at ~2.2 s, waiting
        assertTrue(r.reconnects > 0)
        assertEquals(1, r.connects)
        assertTrue(phone.sent.isEmpty())
        // after VoiceConfig.reconnectTurnWaitMs the request takes the phone's path
        advanceTimeBy(VoiceConfig().reconnectTurnWaitMs + 500)
        assertEquals(2, r.connects)
        val start = phone.all<ClientMessage.AudioStart>().single()
        assertEquals(start.turnId, phone.all<ClientMessage.AudioEnd>().single().turnId)
        assertTrue(phone.audioBytes >= 32_000)
        assertNull(r.state.error)
    }

    @Test fun nothingWorksAndARequestWaitsThenTheErrorIsShown() = runTest {
        val first = Link("first")
        var calls = 0
        val r = Rig(
            this, { t -> t in 500..1500 },
            connect = { calls++; if (calls == 1) first else error("unreachable") },
            reconnect = { error("502") },
        )
        r.session.start()
        runCurrent()
        advanceTimeBy(200)
        first.drop()
        runCurrent()
        advanceTimeBy(2_300 + VoiceConfig().reconnectTurnWaitMs + 500)
        assertEquals(VoicePhase.ERROR, r.state.phase)
        assertTrue(r.state.error != null)
        assertTrue(!r.state.reconnecting)
        assertTrue(!r.micActive)
        assertTrue(r.events.single().error != null)
    }

    @Test fun serverDownLongerThanTheWindowAtRestIsNotAnError() = runTest {
        val first = Link("first")
        var calls = 0
        val r = Rig(this, { false }, connect = { calls++; if (calls == 1) first else error("unreachable") }, reconnect = { error("502") })
        r.session.start()
        runCurrent()
        first.drop()
        runCurrent()
        advanceTimeBy(VoiceConfig().reconnectWindowMs + 3_000)
        // nobody asked anything: no red error, no error cue; the next request tries again
        assertTrue(r.state.phase != VoicePhase.ERROR)
        assertNull(r.state.error)
        assertTrue(!r.state.reconnecting)
        assertTrue(r.reconnects >= 5, "retries: ${r.reconnects}")
        assertEquals(2, r.connects) // the phone's path, once, at the end of the window
    }

    @Test fun aCancelledWaitingRequestNeverReachesTheServer() = runTest {
        val first = Link("first")
        val second = Link("second")
        var calls = 0
        val r = Rig(this, { t -> t in 500..1500 }, connect = { now -> calls++; if (calls == 1) first else if (now < 3_000) error("502") else second })
        r.session.start()
        runCurrent()
        advanceTimeBy(200)
        first.drop()
        runCurrent()
        advanceTimeBy(2_300)
        r.session.interrupt() // the user stops it
        runCurrent()
        advanceTimeBy(1_500)
        assertTrue(r.state.connected)
        assertTrue(second.all<ClientMessage.AudioStart>().isEmpty())
        assertTrue(second.all<ClientMessage.AudioEnd>().isEmpty())
        assertNull(r.state.status)
    }

    @Test fun typedRequestWhileReconnectingIsSentOnTheNewConnection() = runTest {
        val first = Link("first")
        val second = Link("second")
        var calls = 0
        val r = Rig(this, { false }, connect = { now -> calls++; if (calls == 1) first else if (now < 1_500) error("502") else second })
        r.session.start(listenNow = false)
        runCurrent()
        first.drop()
        runCurrent()
        r.session.sendText("Che tempo fa?")
        runCurrent()
        assertEquals(VoicePhase.THINKING, r.state.phase)
        assertTrue(first.all<ClientMessage.Text>().isEmpty())
        advanceTimeBy(2_500)
        assertEquals("Che tempo fa?", second.all<ClientMessage.Text>().single().text)
    }

    // ── the spoken opening of a call (`greet`) ──────────────────────────────

    @Test fun aCallAsksForTheGreetingOnceAndListensWhenItEnds() = runTest {
        val first = Link("first")
        val second = Link("second")
        var calls = 0
        val r = Rig(this, { false }, connect = { calls++; if (calls == 1) first else second })
        r.session.startCall(hour = 9)
        runCurrent()
        first.server(ServerMessage.Ready(sessionId = "s1", profile = null, serverVersion = "x", features = listOf("greet")))
        runCurrent()
        val greet = first.all<ClientMessage.Greet>().single()
        assertEquals(9, greet.hour)
        // the mic is NOT open while the assistant speaks its greeting
        assertTrue(!r.micActive)
        first.server(ServerMessage.TextDone(greet.turnId, "Hi."))
        first.server(ServerMessage.Done(greet.turnId, expectFollowup = false))
        runCurrent()
        assertEquals(VoicePhase.LISTENING, r.state.phase)
        assertTrue(r.micActive)
        // the connection drops and comes back: the call resumes listening, it does not greet again
        first.drop()
        runCurrent()
        advanceTimeBy(3_000)
        second.server(ServerMessage.Ready(sessionId = "s2", profile = null, serverVersion = "x", features = listOf("greet")))
        runCurrent()
        assertTrue(second.all<ClientMessage.Greet>().isEmpty())
    }

    @Test fun aServerWithoutTheGreetFeatureJustListens() = runTest {
        val link = Link("only")
        val r = Rig(this, { false }, connect = { link })
        r.session.startCall(hour = 9)
        runCurrent()
        link.server(ServerMessage.Ready(sessionId = "s1", profile = null, serverVersion = "x", features = listOf("played")))
        runCurrent()
        assertTrue(link.all<ClientMessage.Greet>().isEmpty())
        assertEquals(VoicePhase.LISTENING, r.state.phase)
    }

    @Test fun aSilentServerDoesNotLeaveTheCallDeaf() = runTest {
        val link = Link("only")
        val r = Rig(this, { false }, connect = { link })
        r.session.startCall()
        runCurrent()
        advanceTimeBy(5_000)
        assertTrue(link.all<ClientMessage.Greet>().isEmpty())
        assertEquals(VoicePhase.LISTENING, r.state.phase)
    }

    @Test fun aGreetingTheServerSkipsStillEndsInListening() = runTest {
        val link = Link("only")
        val r = Rig(this, { false }, connect = { link })
        r.session.startCall(hour = 22)
        runCurrent()
        link.server(ServerMessage.Ready(sessionId = "s1", profile = null, serverVersion = "x", features = listOf("greet")))
        runCurrent()
        val greet = link.all<ClientMessage.Greet>().single()
        // «off»: a bare done, no audio
        link.server(ServerMessage.Done(greet.turnId, expectFollowup = false))
        runCurrent()
        assertEquals(VoicePhase.LISTENING, r.state.phase)
    }
}
