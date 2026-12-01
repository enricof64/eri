// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ClockTimerHost
import io.github.enricof64.eri.chat.conversation.ClockTimerPolicy
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.MemoryPendingClockTimerStore
import io.github.enricof64.eri.chat.conversation.PendingClockTimer
import io.github.enricof64.eri.chat.conversation.PhoneTimer
import io.github.enricof64.eri.chat.conversation.TimerRef
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.ChatTimer
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * SPEC §33.4: a `set_timer` while ERI Chat is in the background. Android drops
 * the Clock intent silently there, so the app never claims `ok`: it defers the
 * timer and starts it when the user comes back (after the server's yes), or
 * leaves the server's end push as the one alert.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class DeferredClockTimerTest {

    private class FakeHost : ClockTimerHost {
        var processForeground = true
        var now = 1_000_000L
        override val store = MemoryPendingClockTimerStore()
        val shown = mutableListOf<String>()
        val cancelled = mutableListOf<String>()
        override fun appInForeground() = processForeground
        override fun nowMs() = now
        override fun showReady(timer: PendingClockTimer) { shown += timer.timerId }
        override fun cancelReady(timerId: String) { cancelled += timerId }
    }

    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()
    private val clock = mutableListOf<Pair<Int, String?>>()
    private var clockError: String? = null
    private val host = FakeHost()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm(withHost: Boolean = true) = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> FakeSocket().also { it.autoAnswer = false; sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
        phoneTimer = { s, l -> clock += s to l; clockError },
        clockHost = if (withHost) host else null,
    )

    private fun action(withRef: Boolean = true, endsIn: Double = 540.0) =
        ServerMessage.DeviceActionRequest("srv_1", "t", PhoneTimer.NAME, buildJsonObject {
            put("seconds", 540); put("label", JsonPrimitive("Pasta"))
            if (withRef) { put("timer_id", JsonPrimitive("tmr_1")); put("ends_at", 2000.0 + endsIn); put("server_now", 2000.0) }
        })

    private fun result() = sockets.last().sent.filterIsInstance<ClientMessage.ActionResult>().single()

    // ── the pure decisions ──────────────────────────────────────────────────

    @Test fun policyStartsInTheForegroundAndDefersInTheBackground() {
        val ref = TimerRef("tmr_1", 1540.0, 1000.0)
        assertIs<ClockTimerPolicy.OnAction.StartNow>(ClockTimerPolicy.onAction(true, ref, "Pasta", 0, "c1", canDefer = true))
        val d = ClockTimerPolicy.onAction(false, ref, "Pasta", 10_000, "c1", canDefer = true)
        assertIs<ClockTimerPolicy.OnAction.Defer>(d)
        // the server's end time on the phone's clock, whatever the phone's clock says
        assertEquals(10_000 + 540_000L, d.pending.endsAtMs)
        assertEquals("c1", d.pending.conversationId)
        assertIs<ClockTimerPolicy.OnAction.NotSet>(ClockTimerPolicy.onAction(false, null, "P", 0, null, canDefer = true))
        assertIs<ClockTimerPolicy.OnAction.NotSet>(ClockTimerPolicy.onAction(false, ref, "P", 0, null, canDefer = false))
        // 5 s left: nothing worth deferring
        assertIs<ClockTimerPolicy.OnAction.NotSet>(ClockTimerPolicy.onAction(false, TimerRef("t", 1005.0, 1000.0), "P", 0, null, true))
    }

    @Test fun policyWindowAndTimeLeft() {
        val p = PendingClockTimer("t", "P", endsAtMs = 1_000_000, deferredAtMs = 0)
        assertTrue(ClockTimerPolicy.worthStarting(p, 500_000))
        assertFalse(ClockTimerPolicy.worthStarting(p, 995_000))                       // < 10 s left
        assertFalse(ClockTimerPolicy.worthStarting(p.copy(endsAtMs = 10_000_000), ClockTimerPolicy.WINDOW_MS + 1))
        assertEquals(300, ClockTimerPolicy.secondsLeft(ChatTimer("t", state = ChatTimer.RUNNING, endsAt = 1300.0, serverNow = 1000.0)))
        assertNull(ClockTimerPolicy.secondsLeft(ChatTimer("t", state = ChatTimer.PAUSED, endsAt = 1300.0, serverNow = 1000.0)))
        assertNull(ClockTimerPolicy.secondsLeft(ChatTimer("t", state = ChatTimer.RUNNING, endsAt = 1000.0, serverNow = 1000.0)))
        assertEquals(ClockTimerPolicy.WINDOW_MS, ClockTimerPolicy.notificationTimeoutMs(p.copy(endsAtMs = 100_000_000), 0))
        assertEquals(990_000L - 400_000, ClockTimerPolicy.notificationTimeoutMs(p.copy(deferredAtMs = 500_000), 400_000))
    }

    @Test fun refParsesTheServerFields() {
        assertEquals(TimerRef("tmr_1", 2540.0, 2000.0), PhoneTimer.ref(action().args))
        assertNull(PhoneTimer.ref(action(withRef = false).args))
    }

    // ── the view model ──────────────────────────────────────────────────────

    @Test fun inTheForegroundTheClockStartsAndOkIsReported() = runTest {
        val v = vm()
        v.send("timer pasta")
        sockets.last().emit(action())
        assertEquals(listOf<Pair<Int, String?>>(540 to "Pasta"), clock.toList())
        assertTrue(result().ok)
        assertTrue(host.store.load().isEmpty())
    }

    @Test fun inTheBackgroundItIsDeferredNeverOk() = runTest {
        val v = vm()
        v.send("timer pasta")
        v.onBackground()
        sockets.last().emit(action())
        assertTrue(clock.isEmpty())                                      // never a blocked intent
        val r = result()
        assertFalse(r.ok)
        assertEquals(JsonPrimitive(true), r.result!!.jsonObject["deferred"])
        assertEquals(listOf("tmr_1"), host.store.load().map { it.timerId })
        assertEquals(listOf("tmr_1"), host.shown)
    }

    @Test fun theProcessStateCountsEvenIfTheChatThinksItIsOnScreen() = runTest {
        val v = vm()
        v.send("timer pasta")
        host.processForeground = false                                   // e.g. another app on top
        sockets.last().emit(action())
        assertTrue(clock.isEmpty())
        assertFalse(result().ok)
    }

    @Test fun backInTheAppItStartsForTheTimeLeftAfterTheServerSaysYes() = runTest {
        val v = vm()
        v.send("timer pasta")
        v.onBackground()
        sockets.last().emit(action())
        host.now += 60_000
        v.onForeground()
        assertEquals(listOf("tmr_1" to "set"), history.timerPhoneCalls)
        assertEquals(listOf<Pair<Int, String?>>(300 to "Pasta"), clock.toList())   // the server's time left
        assertTrue(host.store.load().isEmpty())
        assertEquals(listOf("tmr_1"), host.cancelled)
        v.onBackground(); v.onForeground()
        assertEquals(1, clock.size)                                      // exactly once
    }

    @Test fun theServerRefusingMeansNoClockAndThePushStays() = runTest {
        val v = vm()
        v.send("timer pasta")
        v.onBackground()
        sockets.last().emit(action())
        history.timerPhoneAnswer = { _, _ -> throw BrainApiException(409, "timer.too_late", "late") }
        v.onForeground()
        assertTrue(clock.isEmpty())
        assertTrue(host.store.load().isEmpty())
    }

    @Test fun unreachableServerKeepsItForNextTime() = runTest {
        val v = vm()
        v.send("timer pasta")
        v.onBackground()
        sockets.last().emit(action())
        history.offline = true
        v.onForeground()
        assertTrue(clock.isEmpty())
        assertEquals(1, host.store.load().size)
        history.offline = false
        v.onBackground(); v.onForeground()
        assertEquals(1, clock.size)
    }

    @Test fun tooLateOrWindowElapsedIsDroppedWithoutAskingTheServer() = runTest {
        val v = vm()
        v.send("timer pasta")
        v.onBackground()
        sockets.last().emit(action(endsIn = 60.0))
        host.now += 55_000                                               // 5 s left
        v.onForeground()
        assertTrue(history.timerPhoneCalls.isEmpty())
        assertTrue(clock.isEmpty())
        assertTrue(host.store.load().isEmpty())
        assertEquals(listOf("tmr_1"), host.cancelled)
    }

    @Test fun aClockFailureAfterTheYesGivesThePushBack() = runTest {
        val v = vm()
        v.send("timer pasta")
        v.onBackground()
        sockets.last().emit(action())
        clockError = "no Clock app handles SET_TIMER"
        v.onForeground()
        assertEquals(listOf("tmr_1" to "set", "tmr_1" to "failed"), history.timerPhoneCalls)
    }

    @Test fun withoutAHostOrAnOldServerTheBackgroundIsReportedNotSet() = runTest {
        val v = vm(withHost = false)
        v.send("timer pasta")
        v.onBackground()
        sockets.last().emit(action())
        assertTrue(clock.isEmpty())
        val r = result()
        assertFalse(r.ok)
        assertEquals(ClockTimerPolicy.BACKGROUND, r.error)
        assertNull(r.result)
    }
}
