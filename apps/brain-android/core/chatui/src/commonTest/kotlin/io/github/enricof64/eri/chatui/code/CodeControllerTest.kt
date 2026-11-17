package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class CodeControllerTest {
    private class Fake(var result: () -> List<CodeSession>) : CodeBackend {
        val live = MutableSharedFlow<JsonObject?>(extraBufferCapacity = 64)
        var history: List<JsonObject> = emptyList()
        var streams = 0
        val froms = mutableListOf<Int>()
        var failStream: (() -> Throwable?)? = null
        override suspend fun sessions() = result()
        override suspend fun session(id: String) = result().first { it.id == id }
        override suspend fun snapshot(id: String, after: Int) = CodeEventsSnapshot(history.size, history)
        override fun events(id: String, after: Int): Flow<JsonObject?> = flow {
            streams++; froms += after
            failStream?.invoke()?.let { throw it }
            emitAll(live)
        }
    }

    private fun ev(seq: Int, type: String, f: kotlinx.serialization.json.JsonObjectBuilder.() -> Unit = {}) =
        buildJsonObject { put("seq", seq); put("type", type); f() }

    private fun scope() = TestScope(UnconfinedTestDispatcher())

    @Test
    fun listIsNewestFirstAndMarksWork() {
        val sc = scope()
        val c = CodeController(Fake { listOf(CodeSession(id = "a", updated = 1.0), CodeSession(id = "b", updated = 9.0, spaceId = "ws_x")) }, sc)
        c.refresh()
        val s = c.list.value
        assertEquals(listOf("b", "a"), s.sessions.map { it.id })
        assertEquals(CodeAccess.OK, s.access)
        assertTrue(CodeRules.isWork(s.sessions[0]))
        assertFalse(CodeRules.isWork(s.sessions[1]))
    }

    @Test
    fun forbiddenAndNotConfiguredAreAccessStatesNotErrors() {
        val sc = scope()
        val c = CodeController(Fake { throw BrainApiException(403, "code.forbidden", "no") }, sc)
        c.refresh()
        assertEquals(CodeAccess.FORBIDDEN, c.list.value.access)
        assertFalse(c.list.value.error)
        val d = CodeController(Fake { throw BrainApiException(503, "code.not_configured", "no") }, sc)
        d.refresh()
        assertEquals(CodeAccess.NOT_CONFIGURED, d.list.value.access)
    }

    @Test
    fun networkFailureIsOfflineAndKeepsTheOldRows() {
        val sc = scope()
        var fail = false
        val c = CodeController(Fake { if (fail) throw BrainApiException(0, "network", "down") else listOf(CodeSession(id = "a")) }, sc)
        c.refresh()
        fail = true
        c.refresh()
        assertTrue(c.list.value.error && c.list.value.offline)
        assertEquals(1, c.list.value.sessions.size)
    }

    @Test
    fun openAndCloseSession() {
        val sc = scope()
        val c = CodeController(Fake { listOf(CodeSession(id = "a")) }, sc)
        c.openSession("a")
        assertEquals("a", c.open.value)
        c.closeSession()
        assertEquals(null, c.open.value)
    }

    @Test
    fun statusTones() {
        assertEquals(CodeRules.Tone.WAITING, CodeRules.tone(CodeStatus.PENDING_APPROVAL))
        assertEquals(CodeRules.Tone.BAD, CodeRules.tone(CodeStatus.ERROR))
        assertEquals(CodeRules.Tone.IDLE, CodeRules.tone("whatever"))
        assertEquals(CodeRules.AgoUnit.HOUR to 3, CodeRules.ago(0.0, 3 * 3600_000L + 5))
    }

    @Test
    fun openingBuildsTheTurnsFromTheHistoryThenFollowsTheStream() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.RUNNING)) }
        b.history = listOf(ev(1, "user_message") { put("text", "hello") }, ev(2, "text_delta") { put("delta", "Hi") })
        val c = CodeController(b, sc)
        c.openSession("a")
        c.attach()
        assertEquals(listOf("Hi"), c.view.value!!.live.turns.map { it.text })
        assertEquals(2, c.view.value!!.live.seq)
        b.live.tryEmit(ev(3, "text_delta") { put("delta", " there") })
        assertEquals("Hi there", c.view.value!!.live.turns.last().text)
        assertTrue(c.view.value!!.connected)
        assertEquals(listOf(2), b.froms)
    }

    @Test
    fun detachClosesTheStreamAndAttachResumesFromTheLastSeq() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.RUNNING)) }
        b.history = listOf(ev(1, "user_message") { put("text", "x") })
        val c = CodeController(b, sc)
        c.openSession("a")
        c.attach()
        b.live.tryEmit(ev(2, "text_delta") { put("delta", "A") })
        c.detach()
        assertFalse(c.view.value!!.connected)
        b.live.tryEmit(ev(3, "text_delta") { put("delta", "B") })   // nobody listens: not applied
        assertEquals("A", c.view.value!!.live.turns.last().text)
        c.attach()
        assertEquals(listOf(1, 2), b.froms)
    }

    @Test
    fun aDirectSessionWaitingForThePhoneDoesNotStream() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.PENDING_APPROVAL)) }
        val c = CodeController(b, sc)
        c.openSession("a")
        c.attach()
        assertEquals(0, b.streams)
        assertFalse(c.view.value!!.loading)
    }

    @Test
    fun aMissingSessionGoesBackToTheListAndSaysSo() {
        val sc = scope()
        val b = Fake { throw BrainApiException(404, "code.not_found", "gone") }
        val c = CodeController(b, sc)
        c.openSession("a")
        assertTrue(c.notFound.value)
        assertEquals(null, c.view.value)
    }

    @Test
    fun aFailedLoadOffersARetry() {
        val sc = scope()
        var fail = true
        val b = Fake { if (fail) throw BrainApiException(0, "network", "down") else listOf(CodeSession(id = "a")) }
        val c = CodeController(b, sc)
        c.openSession("a")
        assertTrue(c.view.value!!.loadFailed)
        fail = false
        c.retry()
        assertFalse(c.view.value!!.loadFailed)
    }
}
