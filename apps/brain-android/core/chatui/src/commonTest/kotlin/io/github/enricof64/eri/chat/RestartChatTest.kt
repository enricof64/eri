// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.PhoneTimer
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsProtocol
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/**
 * SPEC §217/§219 in ERI Chat: a server restart in the middle of a turn that waits for a phone
 * action. The phone's answer is sent again on the new connection (by the action's `id`), after
 * `hello` and before `attach`; the chat shows «reconnecting», never an error; it keeps trying for
 * longer than for an ordinary drop.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class RestartChatTest {

    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()
    private val hellos = mutableListOf<ClientMessage.Hello>()
    private var failConnects = 0
    private var connectAttempts = 0

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h ->
            connectAttempts++
            hellos += h
            if (failConnects > 0) { failConnects--; error("502") }
            FakeSocket().also { it.autoAnswer = false; sockets += it; it.send(h) }
        },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
        phoneTimer = { _, _ -> null },
    )

    private fun timerCall(id: String) = ServerMessage.DeviceActionRequest(id, "t", PhoneTimer.NAME, buildJsonObject { put("seconds", 60) })

    @Test fun theAnswerToAPhoneActionIsSentAgainByItsIdAfterHelloAndBeforeAttach() = runTest {
        val v = vm()
        v.send("timer di un minuto")
        val first = sockets.single()
        val turn = first.sent.filterIsInstance<ClientMessage.Text>().single().turnId
        val cid = assertNotNull(v.state.value.conversation?.id)
        first.emit(timerCall("srv_42"))
        val answered = first.sent.filterIsInstance<ClientMessage.ActionResult>().single()
        assertEquals("srv_42", answered.id)

        // the server restarts: the error, then the close
        first.emit(ServerMessage.Error(turn, WsProtocol.ERROR_RESTARTING, "the server is restarting: reconnect and retry"))
        first.close()

        // calm: the turn is still running on screen, no error bubble, the text is not handed back
        val s = v.state.value
        assertTrue(s.busy)
        assertFalse(s.messages.last().isError, "no error bubble for a restart")
        assertEquals(null, s.error)

        // the new connection: hello (naming the conversation), the same result with the SAME action id, attach
        val second = sockets.last()
        assertTrue(second !== first, "reconnected")
        assertEquals(cid, hellos.last().conversationId)
        assertEquals("chat", hellos.last().client)
        val order = second.sent.map { it::class.simpleName }
        assertEquals(listOf("Hello", "ActionResult", "Attach"), order)
        val resent = second.sent.filterIsInstance<ClientMessage.ActionResult>().single()
        assertEquals(answered, resent)
        assertEquals("srv_42", resent.id)
        assertEquals(cid, second.sent.filterIsInstance<ClientMessage.Attach>().single().conversationId)
    }

    @Test fun anActionUnexpectedAnswerToTheResendDoesNotFailTheTurn() = runTest {
        // a server without the suspended turns (§219 off) or one that restarted without a row: it answers
        // «action.unexpected» with no turn id; the chat must not read that as «the turn failed»
        val v = vm()
        v.send("timer di un minuto")
        val first = sockets.single()
        val turn = first.sent.filterIsInstance<ClientMessage.Text>().single().turnId
        first.emit(timerCall("srv_7"))
        first.emit(ServerMessage.Error(turn, WsProtocol.ERROR_RESTARTING, ""))
        first.close()
        val second = sockets.last()
        second.emit(ServerMessage.Error(null, WsProtocol.ERROR_ACTION_UNEXPECTED, "no pending device action"))
        val s = v.state.value
        assertFalse(s.messages.last().isError)
        assertEquals(null, v.draft.value)
        assertTrue(s.busy || s.reattaching || s.messages.last().streaming)
    }

    @Test fun nothingIsSentAgainOnceTheTurnIsOver() = runTest {
        val v = vm()
        v.send("timer di un minuto")
        val first = sockets.single()
        val turn = first.sent.filterIsInstance<ClientMessage.Text>().single().turnId
        val cid = assertNotNull(v.state.value.conversation?.id)
        first.emit(timerCall("srv_9"))
        first.emit(ServerMessage.TextDone(turn, "Fatto."))
        first.emit(ServerMessage.Done(turn, conversationId = cid, messageId = "m1"))
        // a later reconnect (any reason) carries no stale answer
        first.close()
        v.onForeground()
        v.send("e poi?")
        assertEquals(2, sockets.size, "the new message opened a new connection")
        val later = sockets.last()
        assertTrue(later.sent.filterIsInstance<ClientMessage.ActionResult>().isEmpty())
    }

    @Test fun afterARestartTheReattachKeepsTryingLongerThanForAnOrdinaryDrop() = runTest {
        val v = vm()
        v.send("timer di un minuto")
        val first = sockets.single()
        val turn = first.sent.filterIsInstance<ClientMessage.Text>().single().turnId
        val cid = assertNotNull(v.state.value.conversation?.id)
        // the server still runs the turn: the REST view says streaming, so only the socket matters
        history.turnStates[cid] = TurnStatus(conversationId = cid, status = TurnStatus.STREAMING, turnId = turn)
        failConnects = 5
        val before = connectAttempts
        first.emit(ServerMessage.Error(turn, WsProtocol.ERROR_RESTARTING, ""))
        first.close()
        // five refused connections: more than the 3 tries of an ordinary drop; each pause is at most 30 s
        advanceTimeBy(120_000)
        assertTrue(connectAttempts - before >= 6, "attempts: ${connectAttempts - before}")
        assertTrue(sockets.size >= 2, "it got through")
        assertFalse(v.state.value.messages.last().isError)
    }

    @Test fun aTurnTheRestartCutIsOfferedAsRetryWithTheSameTurnId() = runTest {
        val v = vm()
        v.send("accendi la luce")
        val first = sockets.single()
        val sent = first.sent.filterIsInstance<ClientMessage.Text>().single()
        val cid = assertNotNull(v.state.value.conversation?.id)
        first.emit(ServerMessage.Error(sent.turnId, WsProtocol.ERROR_RESTARTING, ""))
        first.close()
        val second = sockets.last()
        // the restarted server stored the message and a note (SPEC §217)
        history.pages[cid] = listOf(
            HistoryMessage(id = "u1", seq = 1, role = "user", content = "accendi la luce"),
            HistoryMessage(id = "a1", seq = 2, role = "assistant", content = "Interrotto dal riavvio del server: riprova.", parentId = "u1"),
        )
        // `attach` after the restart: the stored status of the turn is «interrupted» (SPEC §217)
        second.emit(ServerMessage.TurnState(conversationId = cid, status = "error", turnId = sent.turnId, error = WsProtocol.ERROR_INTERRUPTED))
        val cut = v.state.value
        assertEquals(sent.turnId, cut.lostTurnId)
        assertTrue(cut.messages.last().connectionLost, "the bubble offers Retry")
        assertTrue(cut.messages.last().text.isNotBlank(), "the bubble says why")
        // Retry: the same turn id, exactly the same words, in the same conversation
        v.retryConnection()
        val again = second.sent.filterIsInstance<ClientMessage.Text>().single()
        assertEquals(sent.turnId, again.turnId)
        assertEquals("accendi la luce", again.text)
        assertEquals(cid, again.conversationId)
    }

    @Test fun aRestartErrorLeavesTheTurnRunningInTheReducer() {
        val st = ConversationReducer.userTurn(ConversationState(), "t1", "ciao")
        val calm = ConversationReducer.onServer(st, WsProtocol.restartingMessage())
        assertTrue(calm.busy)
        assertTrue(calm.reattaching)
        assertFalse(calm.messages.last().isError)
        // an ordinary error still ends the turn
        assertFalse(ConversationReducer.onServer(st, ServerMessage.Error(null, "internal", "boom")).busy)
    }
}
