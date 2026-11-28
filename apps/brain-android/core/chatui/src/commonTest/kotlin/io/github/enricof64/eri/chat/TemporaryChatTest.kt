package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.temporary.RECONNECT_WINDOW_MS
import io.github.enricof64.eri.chat.temporary.TemporaryChatController
import io.github.enricof64.eri.chat.temporary.TemporaryEnd
import io.github.enricof64.eri.chat.temporary.TemporaryPhase
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * SPEC §713 on the phone: a temporary chat keeps nothing. The controller is built from a connection and a hello and from
 * NOTHING else (no history source, cache, outbox, offline queue or store), so what these tests check is the rest: it says
 * `ephemeral`, sends nothing before the server confirms, never queues, never reconnects, and wipes itself.
 * Invented text only.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class TemporaryChatTest {

    /** A socket whose `ready` is chosen by the test, and that answers a `text` like the real server does. */
    private class Socket(private val ready: ServerMessage? = null) : AssistTransport {
        val sent = mutableListOf<ClientMessage>()
        var closed = false
        private val inbox = Channel<AssistFrame>(Channel.UNLIMITED)
        override val incoming: Flow<AssistFrame> = inbox.receiveAsFlow()
        var answer = true
        fun emit(m: ServerMessage) { inbox.trySend(AssistFrame.Message(m)) }
        fun drop() { inbox.close() }
        override suspend fun send(message: ClientMessage) {
            sent += message
            if (message is ClientMessage.Hello) emit(ready ?: ServerMessage.Ready("s1", ephemeral = true))
            if (message is ClientMessage.Text && answer) {
                emit(ServerMessage.TextDelta(message.turnId, "Hel"))
                emit(ServerMessage.TextDelta(message.turnId, "lo"))
                emit(ServerMessage.TextDone(message.turnId, "Hello"))
                emit(ServerMessage.Done(message.turnId))
            }
            if (message is ClientMessage.Cancel) emit(ServerMessage.Done(message.turnId, cancelled = true))
        }
        override suspend fun sendAudio(pcm: ByteArray) = Unit
        override suspend fun close() { closed = true; inbox.close() }
    }

    private val base = ClientMessage.Hello(
        deviceId = "d", appVersion = "1", conversationId = "c-old", sessionId = "s-old", spaceId = "ws_x",
        cards = listOf("mail"), partials = true, tts = true,
        deviceTools = listOf(io.github.enricof64.eri.shared.model.DeviceToolSpec("set_timer", "t", kotlinx.serialization.json.JsonObject(emptyMap()))),
    )

    private fun controller(socket: Socket = Socket(), onConnect: (ClientMessage.Hello) -> Unit = {}, fail: () -> Boolean = { false }) =
        TemporaryChatController(
            connect = { h ->
                if (fail()) throw io.github.enricof64.eri.shared.net.BrainApiException(0, "network", "offline")
                onConnect(h); socket.send(h); socket
            },
            baseHello = { base },
            dispatcher = UnconfinedTestDispatcher(),
            newTurnId = run { var n = 0; { "t${++n}" } },
            nowMs = { 1L },
        )

    @Test fun hello_says_ephemeral_and_names_nothing_stored() {
        var hello: ClientMessage.Hello? = null
        val c = controller(onConnect = { hello = it })
        c.open()
        val h = hello!!
        assertEquals(true, h.ephemeral)
        assertEquals("chat", h.client)
        assertNull(h.conversationId); assertNull(h.sessionId); assertNull(h.spaceId); assertNull(h.cards); assertNull(h.partials)
        assertTrue(h.deviceTools.isEmpty()); assertFalse(h.tts)
    }

    @Test fun nothing_is_sent_before_the_server_confirms_and_never_when_it_does_not() {
        val old = Socket(ready = ServerMessage.Ready("s1"))      // a server that does not know the flag: ephemeral = false
        val c = controller(old)
        c.open()
        assertEquals(TemporaryPhase.FAILED, c.state.value.phase)
        assertEquals(TemporaryEnd.SERVER_CANNOT, c.state.value.end)
        assertFalse(c.send("my secret"))
        assertTrue(old.sent.none { it is ClientMessage.Text }, "a text went to a server that would record it")
        assertTrue(old.closed)
    }

    @Test fun cannot_send_while_connecting() {
        val c = TemporaryChatController(connect = { kotlinx.coroutines.awaitCancellation() }, baseHello = { base },
            dispatcher = UnconfinedTestDispatcher())
        c.open()
        assertEquals(TemporaryPhase.CONNECTING, c.state.value.phase)
        assertFalse(c.send("hi"))
        assertFalse(c.state.value.hasMessages)
    }

    @Test fun a_turn_streams_and_has_no_conversation() {
        val s = Socket()
        val c = controller(s)
        c.open()
        assertEquals(TemporaryPhase.READY, c.state.value.phase)
        assertTrue(c.send("  hello there  "))
        val st = c.state.value
        assertEquals(listOf(Role.USER, Role.ASSISTANT), st.chat.messages.map { it.role })
        assertEquals("hello there", st.chat.messages[0].text)
        assertEquals("Hello", st.chat.messages[1].text)
        assertFalse(st.chat.messages[1].streaming)
        assertNull(st.chat.conversation)
        val text = s.sent.filterIsInstance<ClientMessage.Text>().single()
        assertNull(text.conversationId); assertNull(text.parentId); assertNull(text.mode); assertNull(text.replyTo); assertNull(text.model)
    }

    @Test fun one_turn_at_a_time_and_empty_is_not_sent() {
        val s = Socket().also { it.answer = false }
        val c = controller(s)
        c.open()
        assertFalse(c.send("   "))
        assertTrue(c.send("first"))
        assertFalse(c.send("second"), "a second message while the first runs")
        assertEquals(1, s.sent.count { it is ClientMessage.Text })
        c.stop()
        assertTrue(s.sent.any { it is ClientMessage.Cancel })
        assertFalse(c.state.value.running)
    }

    @Test fun ending_wipes_everything_and_closes_the_socket() {
        val s = Socket()
        val c = controller(s)
        c.open()
        c.send("a private question")
        assertTrue(c.state.value.hasMessages)
        c.end()
        assertTrue(s.closed)
        assertTrue(s.sent.any { it is ClientMessage.EndSession }, "the server is told to drop the session now")
        assertEquals(TemporaryPhase.ENDED, c.state.value.phase)
        assertEquals(TemporaryEnd.USER, c.state.value.end)
        assertTrue(c.state.value.chat.messages.isEmpty())
        c.end()                                    // twice is fine
        assertFalse(c.send("again"))
    }

    private fun multi(vararg socks: Socket, clock: () -> Long = { 1L }, hellos: MutableList<ClientMessage.Hello> = mutableListOf()): TemporaryChatController {
        val q = ArrayDeque(socks.toList())
        return TemporaryChatController(
            connect = { h -> hellos += h; val s = q.removeFirstOrNull() ?: throw io.github.enricof64.eri.shared.net.BrainApiException(0, "network", "down"); s.send(h); s },
            baseHello = { base }, dispatcher = UnconfinedTestDispatcher(), newTurnId = run { var n = 0; { "t${++n}" } }, nowMs = clock)
    }

    @Test fun a_dropped_socket_keeps_the_chat_and_takes_the_same_session_up_again() {
        val first = Socket(); val second = Socket(); val hellos = mutableListOf<ClientMessage.Hello>()
        val c = multi(first, second, hellos = hellos)
        c.open()
        c.send("one")
        assertEquals(2, c.state.value.chat.messages.size)
        first.drop()                                // the network went away
        // the second socket answered: same session, the messages are still there
        assertEquals(TemporaryPhase.READY, c.state.value.phase)
        assertEquals("s1", hellos.last().sessionId)
        assertEquals(true, hellos.last().ephemeral)
        assertEquals(2, c.state.value.chat.messages.size)
        assertTrue(c.send("two"))
        assertEquals(1, second.sent.count { it is ClientMessage.Text })
    }

    @Test fun while_reconnecting_nothing_can_be_sent_and_nothing_is_queued() {
        val first = Socket()
        val c = multi(first)                         // no second socket: every retry fails
        c.open()
        c.send("one")
        first.drop()
        assertEquals(TemporaryPhase.RECONNECTING, c.state.value.phase)
        assertFalse(c.send("two"))
        assertEquals(1, first.sent.count { it is ClientMessage.Text })
    }

    @Test fun a_session_the_server_no_longer_has_ends_the_chat() {
        val first = Socket()
        val gone = object : AssistTransport {
            val box = Channel<AssistFrame>(Channel.UNLIMITED)
            override val incoming: Flow<AssistFrame> = box.receiveAsFlow()
            override suspend fun send(message: ClientMessage) { if (message is ClientMessage.Hello) box.trySend(AssistFrame.Message(ServerMessage.Error(code = "session.not_found", message = "x"))) }
            override suspend fun sendAudio(pcm: ByteArray) = Unit
            override suspend fun close() { box.close() }
        }
        val q = ArrayDeque<AssistTransport>(listOf(first, gone))
        val c = TemporaryChatController(connect = { h -> val t = q.removeFirst(); t.send(h); t }, baseHello = { base }, dispatcher = UnconfinedTestDispatcher())
        c.open()
        c.send("one")
        first.drop()
        assertEquals(TemporaryPhase.ENDED, c.state.value.phase)
        assertEquals(TemporaryEnd.CONNECTION_LOST, c.state.value.end)
        assertTrue(c.state.value.chat.messages.isEmpty())
    }

    @Test fun after_five_minutes_without_a_connection_the_chat_is_over() {
        var now = 0L
        val first = Socket()
        val c = multi(first, clock = { now })
        c.open()
        c.send("one")
        first.drop()
        assertEquals(TemporaryPhase.RECONNECTING, c.state.value.phase)
        now = RECONNECT_WINDOW_MS + 1
        c.onForeground()                             // the app is back: one more try, past the window
        assertEquals(TemporaryEnd.CONNECTION_LOST, c.state.value.end)
        assertTrue(c.state.value.chat.messages.isEmpty())
        c.open()
        assertEquals(TemporaryPhase.ENDED, c.state.value.phase)
    }

    @Test fun a_server_restart_ends_it_too() {
        val s = Socket()
        val c = controller(s)
        c.open()
        c.send("one")
        s.emit(ServerMessage.Error(code = "server.restarting", message = "restart"))
        assertEquals(TemporaryEnd.CONNECTION_LOST, c.state.value.end)
        assertTrue(c.state.value.chat.messages.isEmpty())
    }

    @Test fun leaving_the_app_ends_it_and_it_stays_ended() {
        val s = Socket()
        val c = controller(s)
        c.open()
        c.send("one")
        c.onBackground()
        assertEquals(TemporaryEnd.BACKGROUND, c.state.value.end)
        assertTrue(c.state.value.chat.messages.isEmpty())
        assertTrue(s.closed)
        c.open()                                   // coming back does not revive it
        assertEquals(TemporaryPhase.ENDED, c.state.value.phase)
        assertTrue(c.state.value.chat.messages.isEmpty())
    }

    @Test fun an_unreachable_server_fails_without_queueing_and_retry_works() {
        var down = true
        val s = Socket()
        val c = controller(s, fail = { down })
        c.open()
        assertEquals(TemporaryPhase.FAILED, c.state.value.phase)
        assertEquals(TemporaryEnd.UNREACHABLE, c.state.value.end)
        assertFalse(c.send("kept for later?"))
        assertTrue(s.sent.isEmpty())
        down = false
        c.retry()
        assertEquals(TemporaryPhase.READY, c.state.value.phase)
        assertTrue(s.sent.none { it is ClientMessage.Text }, "nothing was queued and sent after the retry")
    }

    @Test fun a_chat_that_ended_never_reopens_and_never_sends_a_second_hello() {
        val s = Socket()
        val c = controller(s)
        c.open()
        c.end()
        c.open()                                   // a layout change that recomposes the screen calls open() again
        assertEquals(TemporaryPhase.ENDED, c.state.value.phase)
        assertEquals(1, s.sent.count { it is ClientMessage.Hello })
    }

    @Test fun an_error_before_ready_is_a_refusal_with_its_code_not_a_lost_connection() {
        val refusing = object : AssistTransport {
            val box = Channel<AssistFrame>(Channel.UNLIMITED)
            var closed = false
            override val incoming: Flow<AssistFrame> = box.receiveAsFlow()
            override suspend fun send(message: ClientMessage) {
                if (message is ClientMessage.Hello) box.trySend(AssistFrame.Message(ServerMessage.Error(code = "ephemeral.unsupported", message = "no")))
            }
            override suspend fun sendAudio(pcm: ByteArray) = Unit
            override suspend fun close() { closed = true; box.close() }
        }
        val c = TemporaryChatController(connect = { h -> refusing.send(h); refusing }, baseHello = { base },
            dispatcher = UnconfinedTestDispatcher())
        c.open()
        assertEquals(TemporaryPhase.FAILED, c.state.value.phase)
        assertEquals(TemporaryEnd.REFUSED, c.state.value.end)
        assertEquals("ephemeral.unsupported", c.state.value.errorCode)
        assertTrue(refusing.closed)
        c.retry()                                  // a refusal is not retried: the same hello would be refused again
        assertEquals(TemporaryEnd.REFUSED, c.state.value.end)
    }

    @Test fun a_server_error_shows_in_the_bubble_and_the_chat_goes_on() {
        val s = Socket().also { it.answer = false }
        val c = controller(s)
        c.open()
        c.send("use the cloud model")
        s.emit(ServerMessage.Error(turnId = "t1", code = "ephemeral.cloud_model", message = "no cloud models here"))
        val st = c.state.value
        assertEquals(TemporaryPhase.READY, st.phase)
        assertEquals("no cloud models here", st.chat.messages.last().text)
        assertEquals("ephemeral.cloud_model", st.errorCode)
        assertTrue(st.canSend)
    }
}
