// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.InterruptedTurn
import io.github.enricof64.eri.shared.assist.voice.RESTARTING_STATUS
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.model.WsProtocol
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
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * SPEC §217: the server restarts (error `server.restarting`, close 1012). The client shows a
 * calm state, keeps the conversation, reconnects with a jittered back-off for longer than a
 * normal drop, and offers «Riprova» with the same `turn_id`.
 */
class RestartSessionTest {

    private class Link : AssistTransport {
        val toClient = Channel<AssistFrame>(Channel.UNLIMITED)
        val sent = mutableListOf<ClientMessage>()
        override val incoming: Flow<AssistFrame> = toClient.consumeAsFlow()
        override suspend fun send(message: ClientMessage) { sent += message }
        override suspend fun sendAudio(pcm: ByteArray) {}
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

    private inner class Rig(
        val test: TestScope,
        talk: (Long) -> Boolean = { false },
        connect: (Long) -> Link,
    ) {
        val hellos = mutableListOf<ClientMessage.Hello>()
        val completed = mutableListOf<VoiceEvent.TurnCompleted>()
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
            connect = { h -> hellos += h; connect(test.testScheduler.currentTime) },
            hello = ClientMessage.Hello("test", "dev"),
            capture = mic,
            vad = EnergyVad(),
            playback = Playback(),
            clock = { test.testScheduler.currentTime },
        )
        init { test.backgroundScope.launch { session.events.collect { if (it is VoiceEvent.TurnCompleted) completed += it } } }
        val state get() = session.state.value
    }

    @Test fun restartMidTurnIsCalmKeepsTheConversationAndRetriesTheSameTurn() = runTest {
        val first = Link()
        val second = Link()
        // the server is back only 25 s into the test: longer than a normal drop's 20 s window
        val r = Rig(this, { t -> t in 500..1500 || t in 6_000..7_000 }, connect = { now ->
            if (now == 0L) first else if (now < 25_000) error("502") else second
        })
        r.session.start()
        runCurrent()
        first.server(ServerMessage.Ready("s1"))
        advanceTimeBy(2_400)
        val id1 = first.all<ClientMessage.AudioEnd>().single().turnId
        first.server(ServerMessage.Transcript(id1, "Che ore sono?", final = true))
        first.server(ServerMessage.TextDone(id1, "Sono le dodici."))
        first.server(ServerMessage.Done(id1, conversationId = "c1", messageId = "m1"))
        advanceTimeBy(5_600)                              // the second turn closes about 7,7 s
        assertEquals(2, first.all<ClientMessage.AudioEnd>().size)
        val id2 = first.all<ClientMessage.AudioEnd>().last().turnId
        first.server(ServerMessage.Transcript(id2, "Accendi la luce", final = true))
        runCurrent()
        // the restart: the error a racing turn gets, then the close
        first.server(ServerMessage.Error(id2, WsProtocol.ERROR_RESTARTING, "the server is restarting"))
        first.drop()
        runCurrent()

        // calm: no error text, no error phase, the line says what is happening, the mic stays open
        assertNull(r.state.error)
        assertTrue(r.state.phase != VoicePhase.ERROR)
        assertTrue(r.state.restarting)
        assertTrue(r.state.reconnecting)
        assertEquals(RESTARTING_STATUS, r.state.status)
        assertFalse(r.state.turnActive)
        assertEquals(InterruptedTurn(id2, "Accendi la luce"), r.state.interrupted)
        // the cut turn ends as cancelled, never as an error (no error cue, no red bubble)
        val cut = r.completed.single { it.turnId == id2 }
        assertTrue(cut.cancelled)
        assertNull(cut.error)

        // 70 s later (past the 20 s of a normal drop, inside the 90 s of a restart) it is back,
        // same session, same conversation
        advanceTimeBy(70_000)
        assertTrue(r.state.connected)
        assertFalse(r.state.restarting)
        assertFalse(r.state.reconnecting)
        assertNull(r.state.error)
        assertTrue(r.hellos.size >= 4, "several attempts with a back-off: ${r.hellos.size}")
        val last = r.hellos.last()
        assertEquals("s1", last.sessionId)
        assertEquals("c1", last.conversationId)
        // the very first hello named no conversation: the id comes from what the server told us
        assertNull(r.hellos.first().conversationId)
        second.server(ServerMessage.Ready("s1", features = emptyList()))
        runCurrent()

        // «Riprova»: the SAME turn id and exactly the same words, once, on the new connection
        r.session.retryInterrupted()
        runCurrent()
        val again = second.all<ClientMessage.Text>().single()
        assertEquals(id2, again.turnId)
        assertEquals("Accendi la luce", again.text)
        assertNull(r.state.interrupted)
        second.server(ServerMessage.TextDone(id2, "Fatto."))
        second.server(ServerMessage.Done(id2, conversationId = "c1", messageId = "m3"))
        runCurrent()
        val done = r.completed.last()
        assertEquals(id2, done.turnId)
        assertEquals("Fatto.", done.answer)
        assertNull(done.error)
    }

    @Test fun theCloseCodeAloneIsTheSameAsTheErrorMessage() = runTest {
        // AssistConnection turns a 1012 close into this very message (CloseCodes), so the
        // session needs only one path; a second one with no turn id must not cut a new turn
        val first = Link()
        val second = Link()
        var calls = 0
        val r = Rig(this, connect = { calls++; if (calls == 1) first else second })
        r.session.start(listenNow = false)
        runCurrent()
        first.server(ServerMessage.Ready("s1"))
        r.session.sendText("Ciao")
        runCurrent()
        val id = first.all<ClientMessage.Text>().single().turnId
        first.server(WsProtocol.restartingMessage())
        runCurrent()
        assertNull(r.state.error)
        assertTrue(r.state.restarting)
        assertEquals(InterruptedTurn(id, "Ciao"), r.state.interrupted)
        // the user types something else before the socket's close reaches us
        r.session.sendText("Altro")
        runCurrent()
        first.server(WsProtocol.restartingMessage())
        runCurrent()
        assertTrue(r.state.turnActive, "the new turn is not cut by the repeated notice")
        assertNull(r.state.error)
    }

    @Test fun aSpokenTurnWithoutATranscriptCannotBeRetried() = runTest {
        val first = Link()
        val r = Rig(this, { t -> t in 500..1500 }, connect = { first })
        r.session.start()
        runCurrent()
        first.server(ServerMessage.Ready("s1"))
        advanceTimeBy(2_400)
        val id = first.all<ClientMessage.AudioEnd>().single().turnId
        first.server(ServerMessage.Error(id, WsProtocol.ERROR_RESTARTING, ""))
        runCurrent()
        val i = r.state.interrupted
        assertEquals(id, i?.turnId)
        assertNull(i?.text)
        assertFalse(i!!.canRetry)
        r.session.retryInterrupted()
        runCurrent()
        assertTrue(first.all<ClientMessage.Text>().isEmpty())
    }

    @Test fun anOrdinaryErrorStillShowsAndDoesNotLookLikeARestart() = runTest {
        val first = Link()
        val r = Rig(this, connect = { first })
        r.session.start(listenNow = false)
        runCurrent()
        first.server(ServerMessage.Ready("s1"))
        r.session.sendText("Ciao")
        runCurrent()
        val id = first.all<ClientMessage.Text>().single().turnId
        first.server(ServerMessage.Error(id, "internal", "boom"))
        runCurrent()
        assertEquals("boom", r.state.error)
        assertFalse(r.state.restarting)
        assertNull(r.state.interrupted)
    }
}
