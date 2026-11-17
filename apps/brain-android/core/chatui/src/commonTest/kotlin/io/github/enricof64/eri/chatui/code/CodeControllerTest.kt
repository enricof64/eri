package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.ExperimentalCoroutinesApi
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
        override suspend fun sessions() = result()
        override suspend fun session(id: String) = result().first { it.id == id }
    }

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
}
