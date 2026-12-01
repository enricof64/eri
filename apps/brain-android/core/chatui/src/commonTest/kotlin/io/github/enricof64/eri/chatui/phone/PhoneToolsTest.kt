// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.phone

import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.shared.history.ChatTimer
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.DeviceToolSpec
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §400: the phone's `set_timer` and `current_location` as the server asks for them, and the timer card's «Cancel». */
@OptIn(ExperimentalCoroutinesApi::class)
class PhoneToolsTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private class FakeTools(val answer: (String, JsonObject) -> DeviceOutcome = { _, _ -> DeviceOutcome.ok() }) : ChatDeviceTools {
        override val specs: List<DeviceToolSpec> = listOf(PhoneTimerTool.SPEC)
        val ran = mutableListOf<Pair<String, JsonObject>>()
        val cancelled = mutableListOf<String>()
        override suspend fun run(name: String, args: JsonObject): DeviceOutcome { ran += name to args; return answer(name, args) }
        override fun cancelTimer(timerId: String) { cancelled += timerId }
    }

    /** The fixture with timers on; records the hello and every frame the app sends, and lets the test push server frames. */
    private class Wire : ChatBackend by FixtureChatBackend(pieceDelayMs = 0, filters = true) {
        val hellos = mutableListOf<ClientMessage.Hello>()
        val sent = mutableListOf<ClientMessage>()
        val server = Channel<AssistFrame>(Channel.UNLIMITED)
        var cancelled: String? = null
        override suspend fun connect(hello: ClientMessage.Hello): AssistTransport {
            hellos += hello
            return object : AssistTransport {
                override val incoming: Flow<AssistFrame> = server.receiveAsFlow()
                override suspend fun send(message: ClientMessage) { sent += message }
                override suspend fun sendAudio(pcm: ByteArray) = Unit
                override suspend fun close() = Unit
            }
        }
        override suspend fun timerAction(id: String, action: String): ChatTimer {
            cancelled = "$id:$action"
            return ChatTimer(id = id, label = "Tea", state = ChatTimer.CANCELLED, phone = true)
        }
    }

    private fun TestScope.controller(backend: ChatBackend, tools: ChatDeviceTools?) = ChatHost(
        backend = backend, scope = scope, hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost", deviceTools = tools,
        newTurnId = generateSequence(1) { it + 1 }.map { "t$it" }.iterator().let { ids -> { ids.next() } },
    )

    private fun action(id: String, name: String, args: JsonObject = JsonObject(emptyMap())) =
        AssistFrame.Message(ServerMessage.DeviceActionRequest(id = id, turnId = "t1", name = name, args = args))

    @Test fun theChatConnectionDeclaresTheToolsAndAHostWithoutThemDeclaresNone() = runTest {
        val w = Wire(); val c = controller(w, FakeTools())
        c.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        c.send("hello"); advanceUntilIdle()
        assertEquals(listOf(PhoneTimerTool.NAME), w.hellos.single().deviceTools.map { it.name })
        val plain = Wire(); val p = controller(plain, null)
        p.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        p.send("hello"); advanceUntilIdle()
        assertTrue(plain.hellos.single().deviceTools.isEmpty())
    }

    @Test fun aDeviceActionIsAnsweredExactlyOnce() = runTest {
        val w = Wire(); val tools = FakeTools()
        val c = controller(w, tools)
        c.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        c.send("start a timer"); advanceUntilIdle()
        w.sent.clear()
        w.server.send(action("srv_1", PhoneTimerTool.NAME, buildJsonObject { put("seconds", 90); put("label", "Tea"); put("timer_id", "tm1") }))
        advanceUntilIdle()
        val results = w.sent.filterIsInstance<ClientMessage.ActionResult>()
        assertEquals(1, results.size)
        assertEquals("srv_1", results.single().id)
        assertTrue(results.single().ok)
        assertEquals(PhoneTimerTool.NAME, tools.ran.single().first)
    }

    @Test fun anUnknownActionAndAHostWithoutToolsAreRefusedNotLeftHanging() = runTest {
        val w = Wire(); val c = controller(w, FakeTools())
        c.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        c.send("x"); advanceUntilIdle(); w.sent.clear()
        w.server.send(action("srv_2", "flashlight"))
        advanceUntilIdle()
        val r = w.sent.filterIsInstance<ClientMessage.ActionResult>().single()
        assertFalse(r.ok); assertNotNull(r.error)
        val none = Wire(); val n = controller(none, null)
        n.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        n.send("x"); advanceUntilIdle(); none.sent.clear()
        none.server.send(action("srv_3", PhoneTimerTool.NAME))
        advanceUntilIdle()
        assertFalse(none.sent.filterIsInstance<ClientMessage.ActionResult>().single().ok)
    }

    @Test fun aToolThatThrowsStillAnswersAndATooltipForThePersonShowsAboveTheComposer() = runTest {
        val w = Wire()
        val c = controller(w, FakeTools { _, _ -> throw IllegalStateException("boom") })
        c.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        c.send("x"); advanceUntilIdle(); w.sent.clear()
        w.server.send(action("srv_4", PhoneTimerTool.NAME, buildJsonObject { put("seconds", 5) }))
        advanceUntilIdle()
        val r = w.sent.filterIsInstance<ClientMessage.ActionResult>().single()
        assertFalse(r.ok); assertEquals("boom", r.error)
        // a denied permission: the person is told in their language, the model gets the precise error
        val w2 = Wire()
        val c2 = controller(w2, FakeTools { _, _ -> DeviceOutcome.fail("permission_required[notifications]: off", notice = "Turn notifications on") })
        c2.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        c2.send("x"); advanceUntilIdle(); w2.sent.clear()
        w2.server.send(action("srv_5", PhoneTimerTool.NAME, buildJsonObject { put("seconds", 5) }))
        advanceUntilIdle()
        assertEquals("Turn notifications on", c2.state.value.conversation.error)
    }

    @Test fun cancellingATimerCardStopsTheServerTimerAndThePhoneNotification() = runTest {
        val w = Wire(); val tools = FakeTools()
        val c = controller(w, tools)
        c.open(PhoneFixtures.CHAT); advanceUntilIdle()
        val timer = c.state.value.conversation.messages.flatMap { it.timers }.single()
        assertTrue(c.timersEnabled)
        c.cancelTimer(timer); advanceUntilIdle()
        assertEquals("fx-timer-1:cancel", w.cancelled)
        assertEquals(listOf("fx-timer-1"), tools.cancelled)
        assertEquals(ChatTimer.CANCELLED, c.state.value.conversation.messages.flatMap { it.timers }.single().state)
    }

    @Test fun timerArgumentsFollowAndroidsContract() {
        val ok = PhoneTimerTool.parse(buildJsonObject { put("seconds", 90); put("label", "  Tea "); put("timer_id", "tm1") })
        assertEquals(90, ok?.seconds); assertEquals("Tea", ok?.label); assertEquals("tm1", ok?.timerId)
        assertNull(PhoneTimerTool.parse(buildJsonObject { put("seconds", 0) }))
        assertNull(PhoneTimerTool.parse(buildJsonObject { put("seconds", PhoneTimerTool.MAX_SECONDS + 1) }))
        assertNull(PhoneTimerTool.parse(buildJsonObject { put("label", JsonPrimitive("x")) }))
        assertNull(PhoneTimerTool.parse(buildJsonObject { put("seconds", 5) })?.label)
    }

    @Test fun theFixturePdfHasTheDeclaredPagesAndAValidCrossReferenceTable() {
        val text = PhoneFixtures.pdf().decodeToString()
        assertTrue(text.startsWith("%PDF-1.4"))
        assertEquals(PhoneFixtures.PDF_PAGES, Regex("/Type /Page /").findAll(text).count())
        val start = text.substringAfter("startxref\n").substringBefore("\n").toInt()
        assertTrue(text.substring(start).startsWith("xref"))
        // every xref entry points at "N 0 obj"
        val entries = text.substring(start).lines().drop(3).takeWhile { it.endsWith(" n ") }
        assertTrue(entries.isNotEmpty())
        entries.forEachIndexed { i, e -> assertTrue(text.substring(e.take(10).toInt()).startsWith("${i + 1} 0 obj"), "entry $i") }
    }
}
