package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.chat.code.CodeActivity
import io.github.enricof64.eri.chat.code.CodeApprovalUi
import io.github.enricof64.eri.chat.code.CodeApprovals
import io.github.enricof64.eri.chat.code.CodeBudgetView
import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.shared.history.CodeBudget
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFileSource
import io.github.enricof64.eri.shared.history.CodeHostAccess
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeNetAccess
import io.github.enricof64.eri.shared.history.CodePlan
import io.github.enricof64.eri.shared.history.CodePlanDocs
import io.github.enricof64.eri.shared.history.CodePlanResponse
import io.github.enricof64.eri.shared.history.CodePlanSpec
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.history.CodeUsage
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.components.OrbMode
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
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

/** SPEC 500: the live activity, the budget, the plan documents, server access and «Revoke internet» in the shared controller. */
@OptIn(ExperimentalCoroutinesApi::class)
class CodeLiveTest {
    private class Fake(var session: CodeSession) : CodeBackend {
        val live = MutableSharedFlow<JsonObject?>(extraBufferCapacity = 64)
        var planResult: () -> CodePlanResponse = { CodePlanResponse() }
        var planAsks = 0
        var netRevoked = 0
        var history: List<JsonObject> = emptyList()
        val decided = mutableListOf<String>()

        override suspend fun plan(id: String): CodePlanResponse { planAsks++; return planResult() }
        override suspend fun revokeNet(id: String) {
            netRevoked++
            session = session.copy(netAccess = CodeNetAccess(state = "open"))
        }
        override suspend fun sessions() = listOf(session)
        override suspend fun session(id: String) = session
        override suspend fun snapshot(id: String, after: Int) = CodeEventsSnapshot(history.size, history)
        override fun events(id: String, after: Int): Flow<JsonObject?> = flow { emitAll(live) }
        override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) {}
        override suspend fun uploadFile(id: String, name: String, bytes: ByteArray) {}
        override suspend fun models() = emptyList<CodeModelInfo>()
        override suspend fun setModel(id: String, model: String?, reasoning: String?) = session
        override suspend fun catalog() = io.github.enricof64.eri.shared.history.CodeCatalog()
        override suspend fun create(body: io.github.enricof64.eri.shared.history.CodeCreateRequest) = session
        override suspend fun diff(id: String) = CodeDiff()
        override suspend fun files(src: CodeFileSource, path: String) = CodeFileList(path = path)
        override suspend fun filePreview(src: CodeFileSource, path: String) = ByteArray(0)
        override suspend fun abort(id: String) {}
        override suspend fun resume(id: String) {}
        override suspend fun approval(approvalId: String) = ApprovalRequest(id = approvalId, status = "pending", text = "server", nonce = "n1", expires = 4_000_000_000.0)
        override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) { decided += "$key:$decision" }
    }

    private fun scope() = TestScope(UnconfinedTestDispatcher())
    private fun ev(seq: Int, type: String, f: kotlinx.serialization.json.JsonObjectBuilder.() -> Unit = {}) =
        buildJsonObject { put("seq", seq); put("type", type); f() }
    private fun session() = CodeSession(id = "a", status = CodeStatus.IDLE)

    // ── the plan documents ──────────────────────────────────────────────────

    @Test
    fun theDocumentsAreReadOnlyWhenAsked() {
        val b = Fake(session()).apply {
            planResult = { CodePlanResponse(plan = CodePlan(state = "proposed"), docs = CodePlanDocs(proposal = "# Why", specs = listOf(CodePlanSpec("a/spec.md", "x")))) }
        }
        val c = CodeController(b, scope())
        c.openSession("a")
        assertNull(c.view.value!!.planDocs)
        assertEquals(0, b.planAsks)
        c.loadPlanDocs()
        val st = c.view.value!!.planDocs!!
        assertFalse(st.loading)
        assertEquals("# Why", st.docs?.proposal)
        assertEquals(1, st.docs?.specs?.size)
        assertNull(st.error)
        // the plan of the answer is kept when the stream has not told one yet
        assertEquals("proposed", c.view.value!!.live.plan?.state)
    }

    @Test
    fun noPlanYetIsNotAnErrorButAFailureIs() {
        val b = Fake(session())
        val c = CodeController(b, scope())
        c.openSession("a")
        b.planResult = { throw BrainApiException(404, "code.plan_none", "none") }
        c.loadPlanDocs()
        assertNull(c.view.value!!.planDocs!!.docs)
        assertNull(c.view.value!!.planDocs!!.error)
        b.planResult = { throw BrainApiException(500, "x", "boom") }
        c.loadPlanDocs()
        assertEquals("boom", c.view.value!!.planDocs!!.error)
    }

    @Test
    fun aPlanEventReadsTheDocumentsAgainOnlyOnceTheyWereAsked() {
        val b = Fake(session()).apply { planResult = { CodePlanResponse(docs = CodePlanDocs(proposal = "v1")) } }
        val c = CodeController(b, scope())
        c.openSession("a")
        c.attach()
        b.live.tryEmit(ev(1, "plan") { put("state", "exploring") })
        assertEquals(0, b.planAsks)
        c.loadPlanDocs()
        assertEquals(1, b.planAsks)
        b.planResult = { CodePlanResponse(docs = CodePlanDocs(proposal = "v2")) }
        b.live.tryEmit(ev(2, "plan") { put("state", "proposed") })
        assertEquals(2, b.planAsks)
        assertEquals("v2", c.view.value!!.planDocs!!.docs?.proposal)
    }

    // ── internet and server access ──────────────────────────────────────────

    @Test
    fun revokingInternetCallsTheServerAndReadsTheSessionAgain() {
        val b = Fake(session().copy(netAccess = CodeNetAccess(state = "on")))
        val c = CodeController(b, scope())
        c.openSession("a")
        assertEquals("on", c.view.value!!.session.netAccess?.state)
        c.revokeNet()
        assertEquals(1, b.netRevoked)
        assertEquals("open", c.view.value!!.session.netAccess?.state)
        assertNull(c.view.value!!.busy)
    }

    @Test
    fun serverAccessAskedEarlierShowsItsCardAndGoesWhenDecided() {
        val b = Fake(session().copy(approvals = mapOf(CodeApprovals.HOST_ACCESS to "ap9")))
        val c = CodeController(b, scope(), gate = object : ApprovalGate { override suspend fun unlock(title: String) = true })
        c.openSession("a")
        assertTrue(CodeApprovals.HOST_ACCESS in c.view.value!!.pendingKeys)
        assertTrue(c.view.value!!.approvals[CodeApprovals.HOST_ACCESS] is CodeApprovalUi.CanDecide)
        // denied: no card is left
        c.decide(CodeApprovals.HOST_ACCESS, approve = false)
        assertEquals(listOf("host_access:deny"), b.decided)
        assertFalse(CodeApprovals.HOST_ACCESS in c.view.value!!.pendingKeys)
    }

    @Test
    fun serverAccessAlreadyOnNeedsNoCard() {
        val b = Fake(session().copy(approvals = mapOf(CodeApprovals.HOST_ACCESS to "ap9"), hostAccess = CodeHostAccess(state = "on")))
        val c = CodeController(b, scope())
        c.openSession("a")
        assertFalse(CodeApprovals.HOST_ACCESS in c.view.value!!.pendingKeys)
    }

    // ── activity and budget ─────────────────────────────────────────────────

    @Test
    fun theActivityOfTheStreamReachesThePageAndIdleClearsIt() {
        val b = Fake(session().copy(status = CodeStatus.RUNNING))
        val c = CodeController(b, scope())
        c.openSession("a")
        c.attach()
        b.live.tryEmit(ev(1, "activity") { put("phase", "tool"); put("tool", "bash"); put("args", "ls"); put("elapsed_ms", 1500) })
        val a = c.view.value!!.live.activity
        assertNotNull(a)
        assertEquals(CodeActivity.TOOL, a.phase)
        assertEquals("bash", a.tool)
        assertEquals(OrbMode.LISTENING, orbModeOf(a))
        b.live.tryEmit(ev(2, "activity") { put("phase", "idle") })
        assertNull(c.view.value!!.live.activity)
    }

    @Test
    fun theOrbFollowsThePhase() {
        assertEquals(OrbMode.THINKING, orbModeOf(CodeActivity(CodeActivity.THINKING)))
        assertEquals(OrbMode.SPEAKING, orbModeOf(CodeActivity(CodeActivity.GENERATING)))
        assertEquals(OrbMode.ERROR, orbModeOf(CodeActivity(CodeActivity.RETRYING)))
        assertEquals(OrbMode.IDLE, orbModeOf(CodeActivity(CodeActivity.QUEUED)))
    }

    @Test
    fun theBudgetIsTheLiveOneWithTheTokensOfTheUsage() {
        val s = session().copy(budget = CodeBudget(wallS = 1200.0, maxLlmCalls = 60, promptLlmCalls = 6, promptElapsedS = 60.0), usage = CodeUsage(llmCalls = 6, input = 1000, output = 500))
        val v = CodeBudgetView.of(s, CodeLive())!!
        assertEquals(6, v.llmCalls)
        assertEquals(60, v.maxLlmCalls)
        assertEquals(1500L, v.tokens)
        assertEquals(0.1f, v.fraction)
        assertNull(CodeBudgetView.of(session(), CodeLive()))
        // a live `budget` event wins over the session's
        val live = CodeReducer.apply(CodeLive(), ev(1, "usage") {
            put("llm_calls", 15); put("prompt_llm_calls", 15); put("prompt_elapsed_s", 10.0)
            put("budget", buildJsonObject { put("wall_s", 600.0); put("max_llm_calls", 30) })
        })
        assertEquals(0.5f, CodeBudgetView.of(s, live)!!.fraction)
    }
}
