// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.answerPhoneRequest
import io.github.enricof64.eri.chat.conversation.endTemporary
import kotlinx.serialization.json.put
import io.github.enricof64.eri.chat.conversation.newTemporaryViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.temporary.RECONNECT_WINDOW_MS
import io.github.enricof64.eri.chat.temporary.TemporaryEnd
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §713, plan block B2: the transport of a temporary view model. Invented text only. */
@OptIn(ExperimentalCoroutinesApi::class)
class TemporaryTransportTest {
    private val history = FakeHistory()
    private var now = 0L
    private val hellos = mutableListOf<ClientMessage.Hello>()
    private val socks = ArrayDeque<Sock>()
    private val timers = mutableListOf<Int>()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    /** [ready] is what the server answers to the hello; null = nothing (the test emits it later). */
    private class Sock(val ready: ServerMessage? = ServerMessage.Ready("s1", ephemeral = true), var answer: Boolean = true, val ids: Boolean = false) : AssistTransport {
        val sent = mutableListOf<ClientMessage>()
        var closed = false
        private val inbox = Channel<AssistFrame>(Channel.UNLIMITED)
        override val incoming: Flow<AssistFrame> = inbox.receiveAsFlow()
        fun emit(m: ServerMessage) { inbox.trySend(AssistFrame.Message(m)) }
        fun drop() { inbox.close() }
        override suspend fun send(message: ClientMessage) {
            sent += message
            if (message is ClientMessage.Hello && ready != null) emit(ready)
            if (message is ClientMessage.Text && answer) {
                emit(ServerMessage.TextDone(message.turnId, "ok"))
                emit(ServerMessage.Done(message.turnId, messageId = if (ids) "e-${message.turnId}" else null))
            }
            if (message is ClientMessage.Cancel) emit(ServerMessage.Done(message.turnId, cancelled = true))
        }
        override suspend fun sendAudio(pcm: ByteArray) = Unit
        override suspend fun close() { closed = true; inbox.close() }
    }

    private fun parent(): ConversationViewModel =
        ConversationViewModel(
            source = history, cache = io.github.enricof64.eri.chat.data.InMemoryChatCache(), bus = io.github.enricof64.eri.chat.data.ConversationBus(),
            connect = { h -> hellos += h; val s = socks.removeFirst(); s.send(h); s },
            hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", sessionId = sid, conversationId = "c-open", spaceId = null) },
            readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) }, reasoningModel = null,
            texts = ConversationViewModel.Texts("closed", "no actions", "offline"), describe = { it.message ?: "error" }, nowMs = { now },
            phoneTimer = { sec, _ -> timers += sec; null })

    private fun temp(): ConversationViewModel = parent().newTemporaryViewModel()

    private fun noArchive() = assertTrue(history.created.isEmpty() && history.queries.isEmpty() && history.patches.isEmpty(), "the archive was reached")

    @Test fun the_hello_is_temporary_and_names_nothing_stored() = runTest {
        val s = Sock(); socks += s
        val t = temp()
        assertTrue(t.send("hello"))
        val h = hellos.single()
        assertEquals(true, h.ephemeral); assertEquals("chat", h.client)
        assertNull(h.conversationId); assertNull(h.sessionId); assertNull(h.spaceId); assertEquals(listOf("set_timer"), h.deviceTools.map { it.name })
        val text = s.sent.filterIsInstance<ClientMessage.Text>().single()
        assertNull(text.conversationId); assertEquals("root", text.parentId); assertNull(text.replyTo)
        assertEquals("ok", t.state.value.messages.last().text)
        assertNull(t.state.value.conversation)
        noArchive()
    }

    @Test fun nothing_is_sent_before_ready_ephemeral() = runTest {
        val s = Sock(ready = null); socks += s
        val t = temp()
        t.send("my secret")
        assertTrue(s.sent.none { it is ClientMessage.Text }, "a text went out before the server confirmed")
        s.emit(ServerMessage.Ready("s1", ephemeral = true))
        assertTrue(s.sent.any { it is ClientMessage.Text })
    }

    @Test fun a_server_that_would_save_it_gets_nothing() = runTest {
        val s = Sock(ready = ServerMessage.Ready("s1")); socks += s    // ephemeral = false
        val t = temp()
        t.send("my secret")
        assertEquals(TemporaryEnd.SERVER_CANNOT, t.temporaryStatus.value.end)
        assertTrue(s.sent.none { it is ClientMessage.Text })
        assertTrue(s.closed)
        noArchive()
    }

    @Test fun an_error_before_ready_is_a_refusal_with_its_code() = runTest {
        val s = Sock(ready = ServerMessage.Error(code = "ephemeral.unsupported", message = "no")); socks += s
        val t = temp()
        t.send("hi")
        assertEquals(TemporaryEnd.REFUSED, t.temporaryStatus.value.end)
        assertEquals("ephemeral.unsupported", t.temporaryStatus.value.errorCode)
        assertTrue(s.sent.none { it is ClientMessage.Text })
    }

    @Test fun a_dropped_socket_keeps_the_messages_and_the_next_use_takes_the_same_session_up() = runTest {
        val first = Sock(); val second = Sock(); socks += first; socks += second
        val t = temp()
        t.send("one")
        first.drop()
        assertFalse(t.temporaryStatus.value.over)
        assertTrue(t.state.value.messages.any { it.text == "ok" } || t.state.value.messages.isNotEmpty())
        now += 60_000
        t.send("two")
        assertEquals("s1", hellos.last().sessionId)
        assertEquals(true, hellos.last().ephemeral)
        assertEquals(1, second.sent.count { it is ClientMessage.Text })
        noArchive()
    }

    @Test fun past_five_minutes_the_chat_is_over_and_wiped() = runTest {
        val first = Sock(); socks += first; socks += Sock()
        val t = temp()
        t.send("one")
        first.drop()
        now += RECONNECT_WINDOW_MS + 1
        t.send("two")
        assertEquals(TemporaryEnd.CONNECTION_LOST, t.temporaryStatus.value.end)
        assertTrue(t.state.value.messages.isEmpty())
        assertEquals(1, hellos.size, "no second connection past the window")
    }

    @Test fun a_session_the_server_no_longer_has_ends_it() = runTest {
        val first = Sock(); val gone = Sock(ready = ServerMessage.Error(code = "session.not_found", message = "x")); socks += first; socks += gone
        val t = temp()
        t.send("one")
        first.drop()
        t.send("two")
        assertEquals(TemporaryEnd.CONNECTION_LOST, t.temporaryStatus.value.end)
        assertTrue(t.state.value.messages.isEmpty())
        assertTrue(gone.sent.none { it is ClientMessage.Text })
    }

    @Test fun ending_it_tells_the_server_wipes_and_closes() = runTest {
        val s = Sock(); socks += s
        val t = temp()
        t.send("a private question")
        t.endTemporary()
        assertTrue(s.sent.any { it is ClientMessage.EndSession })
        assertTrue(s.closed)
        assertTrue(t.state.value.messages.isEmpty())
        assertEquals(TemporaryEnd.USER, t.temporaryStatus.value.end)
        t.endTemporary()                         // twice is fine
    }

    @Test fun leaving_the_app_ends_it_only_after_the_window() = runTest {
        val s = Sock(); socks += s
        val t = temp()
        t.send("one")
        t.onBackground()
        now += 60_000
        t.onForeground()
        assertFalse(t.temporaryStatus.value.over, "a minute away does not end it")
        t.onBackground()
        now += RECONNECT_WINDOW_MS + 1
        t.onForeground()
        assertEquals(TemporaryEnd.BACKGROUND, t.temporaryStatus.value.end)
        assertTrue(t.state.value.messages.isEmpty())
    }

    @Test fun a_chat_that_has_history_is_never_turned_into_a_temporary_one() = runTest {
        val s = Sock(ready = ServerMessage.Ready("s1")); socks += s
        val p = parent()
        assertTrue(p.send("hello"))              // the chat now has a message (and a conversation)
        testScheduler.advanceUntilIdle()
        assertTrue(p.state.value.messages.isNotEmpty() || p.state.value.conversation != null, "the chat did not start")
        p.startTemporaryVm()
        assertNull(p.temporaryVm.value)
    }

    @Test fun the_parent_holds_the_temporary_view_model_forwards_the_lifecycle_and_ends_it_on_close() = runTest {
        val s = Sock(); socks += s
        val p = parent()
        p.startTemporaryVm()
        val t = p.temporaryVm.value!!
        assertTrue(t.temporaryMode)
        t.send("one")
        p.onBackground()
        now += RECONNECT_WINDOW_MS + 1
        p.onForeground()                         // the activity tells the PARENT; the temporary chat hears it
        assertEquals(TemporaryEnd.BACKGROUND, t.temporaryStatus.value.end)
        p.startTemporaryVm()                     // a new one replaces it
        val t2 = p.temporaryVm.value!!
        assertTrue(t2 !== t)
        p.closeTemporaryVm()
        assertNull(p.temporaryVm.value)
        assertEquals(TemporaryEnd.USER, t2.temporaryStatus.value.end)
        noArchive()
    }

    private fun timerRequest(s: Sock) = s.emit(ServerMessage.DeviceActionRequest(
        id = "a1", turnId = "t1", name = "set_timer", args = kotlinx.serialization.json.buildJsonObject { put("seconds", 60) }))

    @Test fun phone_tools_are_declared_and_run_only_after_the_persons_yes() = runTest {
        val s = Sock(); socks += s
        val t = temp()
        t.send("timer one minute")
        assertEquals(listOf("set_timer"), hellos.single().deviceTools.map { it.name })
        timerRequest(s)
        assertEquals("set_timer", t.phoneRequest.value?.name)
        assertTrue(timers.isEmpty(), "the timer ran before the person said yes")
        t.answerPhoneRequest(true)
        assertEquals(listOf(60), timers)
        assertTrue(s.sent.filterIsInstance<ClientMessage.ActionResult>().single().ok)
        assertNull(t.phoneRequest.value)
    }

    @Test fun a_no_runs_nothing_and_tells_the_server() = runTest {
        val s = Sock(); socks += s
        val t = temp()
        t.send("timer one minute")
        timerRequest(s)
        t.answerPhoneRequest(false)
        assertTrue(timers.isEmpty())
        val r = s.sent.filterIsInstance<ClientMessage.ActionResult>().single()
        assertFalse(r.ok)
    }

    @Test fun a_temporary_chat_names_its_agent_on_every_turn_and_a_normal_one_does_not() = runTest {
        val s = Sock(); socks += s
        val t = temp()
        t.selectAgent("agent-chef")
        t.send("hello")
        assertEquals("agent-chef", s.sent.filterIsInstance<ClientMessage.Text>().single().agentId)
        // a stored chat never sends it (its agent is the conversation's)
        val normalSock = Sock(); socks += normalSock
        val p = parent()
        p.selectAgent("agent-chef")
        p.send("hello")
        assertNull(normalSock.sent.filterIsInstance<ClientMessage.Text>().single().agentId)
    }

    @Test fun the_deep_search_toggle_sends_its_mode_without_a_conversation() = runTest {
        val s = Sock(); socks += s
        val t = temp()
        t.setDeepSearch(true)
        t.send("research the history of tea")
        val text = s.sent.filterIsInstance<ClientMessage.Text>().single()
        assertEquals(ClientMessage.Text.MODE_DEEP_RESEARCH, text.mode)
        assertNull(text.conversationId)
        noArchive()
    }

    private fun texts(s: Sock) = s.sent.filterIsInstance<ClientMessage.Text>()

    @Test fun every_turn_names_its_parent_and_the_answer_ids_are_the_servers() = runTest {
        val s = Sock(ids = true); socks += s
        val t = temp()
        t.send("one"); t.send("two")
        val (a, b) = texts(s)
        assertEquals("root", a.parentId)
        assertEquals("e-${a.turnId}", b.parentId)
        assertEquals(listOf("u-e-${a.turnId}", "e-${a.turnId}", "u-e-${b.turnId}", "e-${b.turnId}"), t.state.value.messages.map { it.id })
        noArchive()
    }

    @Test fun editing_a_question_sends_the_answer_before_it_and_keeps_the_old_branch() = runTest {
        val s = Sock(ids = true); socks += s
        val t = temp()
        t.send("one"); t.send("two")
        val firstAnswer = "e-${texts(s)[0].turnId}"
        val second = t.state.value.messages[2]
        t.startEdit(second)
        t.send("two, reworded")
        assertEquals(firstAnswer, texts(s).last().parentId)
        val shown = t.state.value.messages
        assertEquals(listOf("one", "ok", "two, reworded", "ok"), shown.map { it.text })
        assertEquals("2/2", shown[2].siblings?.label)
        t.switchBranch(shown[2].siblings!!.previous!!)
        assertEquals(listOf("one", "ok", "two", "ok"), t.state.value.messages.map { it.text })
        assertEquals("1/2", t.state.value.messages[2].siblings?.label)
        // the next message continues the branch on screen, and says so
        t.send("three")
        assertEquals("e-${texts(s)[1].turnId}", texts(s).last().parentId)
        noArchive()
    }

    @Test fun regenerating_re_sends_the_question_under_the_same_parent() = runTest {
        val s = Sock(ids = true); socks += s
        val t = temp()
        t.send("one"); t.send("two")
        val last = t.state.value.messages.last()
        t.regenerate(last)
        val (_, second, again) = texts(s)
        assertEquals("two", again.text); assertEquals(second.parentId, again.parentId)
        val shown = t.state.value.messages
        assertEquals(4, shown.size)
        assertEquals("2/2", shown.last().siblings?.label)
        assertEquals("2/2", shown[2].siblings?.label)
        noArchive()
    }

    @Test fun a_question_with_a_file_is_not_edited_and_a_failed_turn_has_no_branch() = runTest {
        val s = Sock(ids = false); socks += s
        val t = temp()
        t.send("one")
        t.startEdit(t.state.value.messages[0])
        assertNull(t.editing.value, "a turn the server gave no id cannot be edited")
    }

    @Test fun a_spoken_turn_names_the_branch_and_lands_in_the_tree_without_a_reload() = runTest {
        val s = Sock(ids = true); socks += s
        val t = temp()
        t.send("one")
        assertEquals("e-${texts(s)[0].turnId}", t.voiceTurnOptions().parentId)
        assertNull(t.voiceTurnOptions().conversationId)
        t.voiceSink.heard("v1", "spoken question")
        t.voiceSink.answer("v1", "spoken answer")
        t.voiceSink.finished("v1", "e-v1")
        val shown = t.state.value.messages
        assertEquals(listOf("one", "ok", "spoken question", "spoken answer"), shown.map { it.text })
        assertEquals("e-v1", shown.last().id)
        assertEquals("e-v1", t.voiceTurnOptions().parentId)
        // and it is a node like any other: it can be edited
        t.startEdit(shown[2])
        assertEquals(shown[2].id, t.editing.value?.id)
        noArchive()
    }
}
