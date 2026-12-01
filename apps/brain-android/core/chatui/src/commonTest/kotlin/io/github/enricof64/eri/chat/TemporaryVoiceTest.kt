// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.TemporaryRefused
import io.github.enricof64.eri.chat.temporary.TemporaryEnd
import io.github.enricof64.eri.chat.voice.connectTemporaryVoice
import io.github.enricof64.eri.chat.voice.temporaryVoiceHello
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/** SPEC §713.8, plan block B9b: the voice socket of a temporary chat sends nothing before the server says `ephemeral`. Invented data only. */
class TemporaryVoiceTest {
    private class Fake(first: ServerMessage?) : AssistTransport {
        val sent = mutableListOf<ClientMessage>()
        var closed = false
        private val inbox = Channel<AssistFrame>(Channel.UNLIMITED)
        init { if (first != null) inbox.trySend(AssistFrame.Message(first)) }
        fun emit(m: ServerMessage) { inbox.trySend(AssistFrame.Message(m)) }
        override val incoming: Flow<AssistFrame> = inbox.receiveAsFlow()
        override suspend fun send(message: ClientMessage) { sent += message }
        override suspend fun sendAudio(pcm: ByteArray) = Unit
        override suspend fun close() { closed = true; inbox.close() }
    }

    private val base = ClientMessage.Hello(deviceId = "d", appVersion = "t", conversationId = "c-open", spaceId = "w", sessionId = null)

    @Test fun the_hello_takes_up_the_session_and_names_nothing_stored() {
        val h = temporaryVoiceHello(base, "s-1")
        assertEquals(true, h.ephemeral); assertEquals("s-1", h.sessionId); assertEquals(true, h.tts)
        assertEquals(null, h.conversationId); assertEquals(null, h.spaceId); assertTrue(h.deviceTools.isEmpty())
    }

    @Test fun an_ephemeral_ready_passes_and_is_replayed_to_the_voice_session() = runTest { withContext(Dispatchers.Default) {
        val f = Fake(ServerMessage.Ready("s-1", ephemeral = true))
        val t = connectTemporaryVoice(temporaryVoiceHello(base, "s-1"), { f })
        val first = (t.incoming.first() as AssistFrame.Message).message
        assertTrue(first is ServerMessage.Ready && first.ephemeral)
        f.emit(ServerMessage.Done("t1"))
        t.close(); assertTrue(f.closed)
    } }

    @Test fun a_server_that_does_not_say_ephemeral_gets_nothing_and_is_closed() = runTest { withContext(Dispatchers.Default) {
        val f = Fake(ServerMessage.Ready("s-1"))
        val e = assertFailsWith<TemporaryRefused> { connectTemporaryVoice(temporaryVoiceHello(base, "s-1"), { f }) }
        assertEquals(TemporaryEnd.SERVER_CANNOT, e.end)
        assertTrue(f.closed); assertTrue(f.sent.isEmpty())
    } }

    @Test fun an_error_before_ready_is_a_refusal_with_its_code() = runTest { withContext(Dispatchers.Default) {
        val f = Fake(ServerMessage.Error(code = "session.not_found", message = "gone"))
        val e = assertFailsWith<TemporaryRefused> { connectTemporaryVoice(temporaryVoiceHello(base, "s-1"), { f }) }
        assertEquals(TemporaryEnd.REFUSED, e.end); assertEquals("session.not_found", e.code)
        assertTrue(f.closed)
    } }
}
