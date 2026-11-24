package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeCli
import io.github.enricof64.eri.shared.history.CodeCliEvent
import io.github.enricof64.eri.shared.history.CodeCliEvents
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §495: ERI Code lists the `eri` CLI's mirrored sessions and opens them read only. */
@OptIn(ExperimentalCoroutinesApi::class)
class CodeCliControllerTest {
    private class Fake(val rows: List<CodeSession>, val total: Int = 5) : CodeBackend {
        val asked = mutableListOf<Int>()
        val deleted = mutableListOf<String>()
        var failDelete = false
        var failEvents: Throwable? = null
        override suspend fun sessions() = rows
        override suspend fun cliEvents(id: String, after: Int, limit: Int): CodeCliEvents {
            failEvents?.let { throw it }
            asked += after
            val all = (0 until total).map { CodeCliEvent(id = "e$it", seq = it, kind = "message", body = buildJsonObject { put("role", "user"); put("text", "m$it") }) }
            return CodeCliEvents(all.filter { it.seq > after }.take(limit))
        }
        override suspend fun deleteCli(id: String) { if (failDelete) throw BrainApiException(500, "x", "no"); deleted += id }
        // none of these may ever be called for a mirrored session
        override suspend fun session(id: String): CodeSession = error("session route")
        override suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot = error("events route")
        override fun events(id: String, after: Int): Flow<JsonObject?> = emptyFlow()
        override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) = error("message")
        override suspend fun uploadFile(id: String, name: String, bytes: ByteArray) = error("upload")
        override suspend fun models() = emptyList<io.github.enricof64.eri.shared.history.CodeModelInfo>()
        override suspend fun setModel(id: String, model: String?, reasoning: String?): CodeSession = error("model")
        override suspend fun catalog() = io.github.enricof64.eri.shared.history.CodeCatalog()
        override suspend fun create(body: io.github.enricof64.eri.shared.history.CodeCreateRequest): CodeSession = error("create")
        override suspend fun diff(id: String) = io.github.enricof64.eri.shared.history.CodeDiff()
        override suspend fun files(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = io.github.enricof64.eri.shared.history.CodeFileList(path = path)
        override suspend fun filePreview(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = ByteArray(0)
        override suspend fun abort(id: String) = error("abort")
        override suspend fun resume(id: String) = error("resume")
        override suspend fun approval(approvalId: String): ApprovalRequest = error("approval")
        override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) = error("decide")
    }

    private val cli = CodeSession(id = "cli-1", origin = "cli", readOnly = true, status = "mirrored", title = "fix", machine = "mac", updated = 50.0)
    private val code = CodeSession(id = "c1", status = "idle", updated = 100.0)
    private fun scope() = TestScope(UnconfinedTestDispatcher())

    @Test
    fun cliRowsAreListedWithTheOthersNewestFirst() {
        val c = CodeController(Fake(listOf(cli, code)), scope())
        c.refresh()
        assertEquals(listOf("c1", "cli-1"), c.list.value.sessions.map { it.id })
        assertTrue(c.list.value.sessions[1].isCli)
    }

    @Test
    fun openingACliRowReadsEveryPageAfterTheLastSeq() {
        val f = Fake(listOf(cli), total = 5)
        val c = CodeController(f, scope())
        c.refresh()
        c.openSession("cli-1")   // a cli id never goes through the Code session routes
        assertNull(c.open.value)
        assertNull(c.view.value)
        val v = assertNotNull(c.cli.value)
        assertEquals(listOf(0, 1, 2, 3, 4), v.events.map { it.seq })
        assertFalse(v.loading || v.failed)
        assertEquals(-1, f.asked.first())
        assertTrue(v.session.readOnly && v.session.isCli)
    }

    @Test
    fun pagesAreFollowedWhileTheyAreFull() {
        val f = Fake(listOf(cli), total = CodeCli.PAGE_LIMIT + 7)
        val c = CodeController(f, scope())
        c.openCli("cli-1")
        assertEquals(CodeCli.PAGE_LIMIT + 7, c.cli.value!!.events.size)
        assertEquals(listOf(-1, CodeCli.PAGE_LIMIT - 1), f.asked)
    }

    @Test
    fun aFailureWithNothingReadIsRetryableAnd404ClosesIt() {
        val f = Fake(listOf(cli))
        f.failEvents = BrainApiException(0, "network", "down")
        val c = CodeController(f, scope())
        c.openCli("cli-1")
        assertTrue(c.cli.value!!.failed)
        f.failEvents = null
        c.retryCli()
        assertFalse(c.cli.value!!.failed)
        assertEquals(5, c.cli.value!!.events.size)
        f.failEvents = BrainApiException(404, "code.not_found", "gone")
        c.openCli("cli-1")
        assertNull(c.cli.value)
        assertTrue(c.notFound.value)
    }

    @Test
    fun deleteRemovesTheRowAndAFailureKeepsThePage() {
        val f = Fake(listOf(cli, code))
        val c = CodeController(f, scope())
        c.refresh()
        c.openCli("cli-1")
        f.failDelete = true
        c.deleteCli()
        assertNotNull(c.cli.value)
        assertFalse(c.cli.value!!.deleting)
        f.failDelete = false
        c.deleteCli()
        assertEquals(listOf("cli-1"), f.deleted)
        assertNull(c.cli.value)
    }

    @Test
    fun detachStopsThePoll() {
        val c = CodeController(Fake(listOf(cli)), scope())
        c.openCli("cli-1")
        c.attachCli()
        c.detachCli()
        c.closeCli()
        assertNull(c.cli.value)
    }
}
