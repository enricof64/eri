// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.PhoneTimer
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.ChatTimer
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** In-chat timers in ERI Chat (SPEC §33): the Clock timer behind the card, and the card's state. */
@OptIn(ExperimentalCoroutinesApi::class)
class TimerChatTest {

    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()
    private val hellos = mutableListOf<ClientMessage.Hello>()
    private val clock = mutableListOf<Pair<Int, String?>>()
    private var auto = true

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm(phone: (suspend (Int, String?) -> String?)? = { s, l -> clock += s to l; null }) = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> hellos += h; FakeSocket().also { it.autoAnswer = auto; sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
        phoneTimer = phone,
    )

    private fun timer(state: String = ChatTimer.RUNNING, phone: Boolean? = true) = ChatTimer(
        id = "tmr_1", label = "Pasta", durationS = 540, startedAt = 1000.0, endsAt = 1540.0,
        remainingS = 540, state = state, phone = phone)

    @Test fun helloDeclaresOnlyTheClockTimer() = runTest {
        vm().send("ciao")
        assertEquals(listOf(PhoneTimer.NAME), hellos.single().deviceTools.map { it.name })
        assertEquals("chat", hellos.single().client)
    }

    @Test fun withoutTheClockNothingIsDeclaredAndActionsAreRefused() = runTest {
        val v = vm(phone = null)
        v.send("ciao")
        assertTrue(hellos.single().deviceTools.isEmpty())
        sockets.last().emit(ServerMessage.DeviceActionRequest("srv_1", "t", PhoneTimer.NAME,
            buildJsonObject { put("seconds", 60) }))
        val r = sockets.last().sent.filterIsInstance<ClientMessage.ActionResult>().single()
        assertEquals(false, r.ok)
    }

    @Test fun setTimerActionSetsTheClockAndAnswers() = runTest {
        val v = vm()
        v.send("timer pasta")
        sockets.last().emit(ServerMessage.DeviceActionRequest("srv_1", "t", PhoneTimer.NAME,
            buildJsonObject { put("seconds", 540); put("label", JsonPrimitive("Pasta")) }))
        assertEquals(listOf<Pair<Int, String?>>(540 to "Pasta"), clock.toList())
        val r = sockets.last().sent.filterIsInstance<ClientMessage.ActionResult>().single()
        assertEquals("srv_1", r.id)
        assertTrue(r.ok)
        // another phone action is still refused (only set_timer is declared)
        sockets.last().emit(ServerMessage.DeviceActionRequest("srv_2", "t", "send_sms", buildJsonObject { }))
        assertEquals(false, sockets.last().sent.filterIsInstance<ClientMessage.ActionResult>().last().ok)
    }

    @Test fun aClockFailureIsReportedSoTheServerNotifiesInstead() = runTest {
        val v = vm(phone = { _, _ -> "no Clock app handles SET_TIMER" })
        v.send("timer")
        sockets.last().emit(ServerMessage.DeviceActionRequest("srv_1", "t", PhoneTimer.NAME,
            buildJsonObject { put("seconds", 60) }))
        val r = sockets.last().sent.filterIsInstance<ClientMessage.ActionResult>().single()
        assertEquals(false, r.ok)
        assertEquals("no Clock app handles SET_TIMER", r.error)
    }

    @Test fun badArgumentsNeverReachTheClock() = runTest {
        val v = vm()
        v.send("timer")
        sockets.last().emit(ServerMessage.DeviceActionRequest("srv_1", "t", PhoneTimer.NAME,
            buildJsonObject { put("seconds", 0) }))
        assertTrue(clock.isEmpty())
        assertNull(PhoneTimer.parse(buildJsonObject { put("seconds", 90000) }))
    }

    @Test fun timersArriveLiveWithDoneAndFromTheArchive() {
        val st = ConversationReducer.userTurn(ConversationState(), "t1", "timer pasta")
        val live = ConversationReducer.onServer(st, ServerMessage.TimerUpdated("t1", timer()))
        assertEquals(listOf("tmr_1"), live.messages.last().timers.map { it.id })
        val done = ConversationReducer.onServer(live, ServerMessage.Done("t1", timers = listOf(timer(phone = true),
            timer().copy(id = "tmr_2", label = "Sugo"))))
        assertEquals(listOf("Pasta", "Sugo"), done.messages.last().timers.map { it.label })
        val archived = ConversationReducer.fromArchive(HistoryMessage(id = "a1", role = "assistant", timers = listOf(timer())))
        assertEquals("tmr_1", archived.timers.single().id)
    }

    @Test fun cancelUpdatesTheCard() = runTest {
        val v = vm()
        auto = false
        v.send("timer pasta")
        val turn = v.state.value.turnId!!
        sockets.last().emit(ServerMessage.TimerUpdated(turn, timer()))
        assertEquals(ChatTimer.RUNNING, v.state.value.messages.flatMap { it.timers }.single().state)
        v.cancelTimer(timer())
        assertEquals(listOf("tmr_1" to "cancel"), history.timerActions)
        assertEquals(ChatTimer.CANCELLED, v.state.value.messages.flatMap { it.timers }.single().state)
    }
}
