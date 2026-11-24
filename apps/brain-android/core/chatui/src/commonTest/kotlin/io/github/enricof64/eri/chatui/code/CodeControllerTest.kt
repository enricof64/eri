package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.model.ApprovalRequest
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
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
        val sent = mutableListOf<String>()
        val decided = mutableListOf<String>()
        var aborted = 0
        var approval = ApprovalRequest(id = "ap1", status = "pending", text = "run tests", nonce = "n1", expires = 4_000_000_000.0)
        var diffResult: () -> io.github.enricof64.eri.shared.history.CodeDiff = { io.github.enricof64.eri.shared.history.CodeDiff() }
        override suspend fun diff(id: String) = diffResult()
        val browsed = mutableListOf<String>()
        override suspend fun files(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String): io.github.enricof64.eri.shared.history.CodeFileList {
            browsed += path
            return io.github.enricof64.eri.shared.history.CodeFileList(path = path)
        }
        var preview: () -> ByteArray = { "x".encodeToByteArray() }
        override suspend fun filePreview(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = preview()
        var catalogResult: () -> io.github.enricof64.eri.shared.history.CodeCatalog = { io.github.enricof64.eri.shared.history.CodeCatalog() }
        override suspend fun catalog() = catalogResult()
        val created = mutableListOf<io.github.enricof64.eri.shared.history.CodeCreateRequest>()
        override suspend fun create(body: io.github.enricof64.eri.shared.history.CodeCreateRequest): CodeSession {
            created += body
            return CodeSession(id = "new1", mode = body.mode, path = body.path, status = CodeStatus.IDLE, awaitingFirstMessage = true)
        }
        val uploaded = mutableListOf<String>()
        val attached = mutableListOf<List<String>>()
        var models: List<CodeModelInfo> = emptyList()
        val modelCalls = mutableListOf<String>()
        override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) { sent += "$delivery:$text"; attached += attachments }
        override suspend fun uploadFile(id: String, name: String, bytes: ByteArray) { uploaded += name }
        override suspend fun models() = models
        override suspend fun setModel(id: String, model: String?, reasoning: String?): CodeSession {
            modelCalls += "$model/$reasoning"
            return CodeSession(id = id, status = CodeStatus.IDLE, model = model)
        }
        val finished = mutableListOf<String>()
        var finishResult = io.github.enricof64.eri.shared.history.CodeFinishResult(action = "keep")
        override suspend fun finish(id: String, body: io.github.enricof64.eri.shared.history.CodeFinishRequest): io.github.enricof64.eri.shared.history.CodeFinishResult {
            finished += "${body.action}:${body.connectionId}:${body.repoName}"
            return finishResult
        }
        val modeCalls = mutableListOf<String>()
        var modeResult: () -> io.github.enricof64.eri.shared.history.CodeModeResult = { io.github.enricof64.eri.shared.history.CodeModeResult(codeMode = "plan") }
        override suspend fun setCodeMode(id: String, codeMode: String, openspecInit: Boolean?, confirmed: Boolean?): io.github.enricof64.eri.shared.history.CodeModeResult {
            modeCalls += "$codeMode:$openspecInit:$confirmed"
            return modeResult()
        }
        val reviews = mutableListOf<String>()
        override suspend fun reviewPlan(id: String, action: String, feedback: String): JsonObject { reviews += "$action:$feedback"; return JsonObject(emptyMap()) }
        override suspend fun abort(id: String) { aborted++ }
        override suspend fun resume(id: String) {}
        override suspend fun approval(approvalId: String) = approval
        override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) { decided += "$key:$decision:$nonce:$remember" }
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

    private fun gate(result: Boolean?) = object : ApprovalGate { override suspend fun unlock(title: String) = result }

    private fun waitingBackend() = Fake { listOf(CodeSession(id = "a", status = CodeStatus.WAITING_APPROVAL, approvals = mapOf("r1" to "ap1"))) }.also {
        it.history = listOf(
            ev(1, "user_message") { put("text", "go") },
            ev(2, "approval_pending") { put("request_id", "r1"); put("reason", "run tests"); put("tool", "bash"); put("remember", true) },
        )
    }

    @Test
    fun anApprovalIsDecidedOnlyAfterTheUnlockAndNeverWithoutOne() {
        val sc = scope()
        val b = waitingBackend()
        val c = CodeController(b, sc, gate = gate(true), nowMillis = { 1_000L })
        c.openSession("a"); c.attach()
        assertTrue(c.view.value!!.approvals["r1"] is io.github.enricof64.eri.chat.code.CodeApprovalUi.CanDecide)
        c.decide("r1", approve = true, remember = true)
        assertEquals(listOf("r1:approve:n1:true"), b.decided)

        val b2 = waitingBackend()
        val locked = CodeController(b2, sc, gate = gate(false), nowMillis = { 1_000L })
        locked.openSession("a"); locked.attach()
        locked.decide("r1", approve = true)
        assertTrue(b2.decided.isEmpty())

        val b3 = waitingBackend()
        val noGate = CodeController(b3, sc, gate = null, nowMillis = { 1_000L })
        noGate.openSession("a"); noGate.attach()
        assertFalse(noGate.canApprove)
        noGate.decide("r1", approve = true)
        assertTrue(b3.decided.isEmpty())
        noGate.decide("r1", approve = false)            // a deny needs no unlock
        assertEquals(listOf("r1:deny:n1:false"), b3.decided)
    }

    @Test
    fun anExpiredOrDecidedRequestCannotBeAnswered() {
        val sc = scope()
        val b = waitingBackend()
        b.approval = b.approval.copy(expires = 1.0)   // long gone
        val c = CodeController(b, sc, gate = gate(true), nowMillis = { 5_000_000L })
        c.openSession("a"); c.attach()
        assertTrue(c.view.value!!.approvals["r1"] is io.github.enricof64.eri.chat.code.CodeApprovalUi.Decided)
        c.decide("r1", approve = true)
        assertTrue(b.decided.isEmpty())
    }

    @Test
    fun sendQueuesAFollowUpWhileTheAgentWorksAndStopAborts() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.RUNNING)) }
        b.history = listOf(ev(1, "user_message") { put("text", "go") })
        val c = CodeController(b, sc)
        c.openSession("a"); c.attach()
        assertTrue(c.send("  and also X "))
        assertEquals(listOf("follow_up:and also X"), b.sent)
        assertFalse(c.send("   "))
        c.abort()
        assertEquals(1, b.aborted)
    }

    @Test
    fun sendIsRefusedOnAClosedSessionAndPromptIsUsedWhenIdle() {
        val sc = scope()
        val closed = Fake { listOf(CodeSession(id = "a", status = CodeStatus.FINISHED)) }
        val cc = CodeController(closed, sc)
        cc.openSession("a")
        assertFalse(cc.send("hello"))
        val idle = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE)) }
        val ci = CodeController(idle, sc)
        ci.openSession("a")
        assertTrue(ci.send("hello"))
        assertEquals(listOf("prompt:hello"), idle.sent)
    }

    @Test
    fun resumeIsOfferedAfterAStoppedRunOnly() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE)) }
        b.history = listOf(ev(1, "user_message") { put("text", "go") }, ev(2, "done") { put("status", "aborted") })
        val c = CodeController(b, sc)
        c.openSession("a")
        assertTrue(c.view.value!!.canResume)
        b.history = listOf(ev(1, "user_message") { put("text", "go") }, ev(2, "done") { put("status", "ok") })
        c.retry()
        assertFalse(c.view.value!!.canResume)
    }

    private val local = CodeModelInfo(id = "m1", label = "Local one", codeRoles = listOf("executor"), reasoningOptions = listOf("off", "high"), startReasoning = "high")
    private val paidModel = CodeModelInfo(id = "m2", label = "Paid two", paid = true, codeRoles = listOf("executor"))

    @Test
    fun theModelChangesBetweenPromptsAndAPaidOneAsksFirst() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE, model = "m1")) }
        b.models = listOf(local, paidModel)
        val c = CodeController(b, sc)
        c.openSession("a")
        assertTrue(c.view.value!!.canChangeModel)
        c.changeModel("m2")
        assertEquals(paidModel, c.view.value!!.paidSwitch)
        assertTrue(b.modelCalls.isEmpty())
        c.confirmPaidSwitch()
        assertEquals(listOf("m2/null"), b.modelCalls)
    }

    @Test
    fun theModelCannotChangeWhileTheAgentWorks() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.RUNNING, model = "m1")) }
        b.models = listOf(local, paidModel)
        val c = CodeController(b, sc)
        c.openSession("a")
        assertFalse(c.view.value!!.canChangeModel)
        c.changeModel("m2")
        assertEquals(null, c.view.value!!.paidSwitch)
        assertTrue(b.modelCalls.isEmpty())
    }

    @Test
    fun keepAndDiscardCallFinishAndSayWhatHappened() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE)) }
        val c = CodeController(b, sc)
        val seen = mutableListOf<CodeNotice>()
        sc.backgroundScope.launch { c.notices.collect { seen += it } }
        c.openSession("a")
        c.finish("keep")
        c.finish("discard")
        assertEquals(listOf("keep:null:null", "discard:null:null"), b.finished)
        assertEquals(listOf(CodeNotice.Kept, CodeNotice.Discarded), seen)
        assertFalse(c.view.value!!.prPending)
    }

    @Test
    fun aPrWaitsForThePhoneAndAFinishedEventClearsIt() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE, mode = "worktree")) }
        b.finishResult = io.github.enricof64.eri.shared.history.CodeFinishResult(action = "pr", status = "approval_pending", approvalId = "ap9")
        val c = CodeController(b, sc)
        c.openSession("a")
        c.attach()
        c.finish("pr", "conn1")
        val v = c.view.value!!
        assertEquals(listOf("pr:conn1:null"), b.finished)
        assertTrue(v.prPending)
        assertTrue("pr" in v.pendingKeys)
        b.live.tryEmit(ev(1, "finished"))
        assertFalse(c.view.value!!.prPending)
    }

    @Test
    fun publishNamesTheRepositoryAfterTheProjectFolder() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE, mode = "new", path = "my-app")) }
        val c = CodeController(b, sc)
        c.openSession("a")
        c.finish("publish", "conn1")
        assertEquals(listOf("publish:conn1:my-app"), b.finished)
    }

    @Test
    fun finishIsOnlyForAnIdleOpenSession() {
        val sc = scope()
        val c = CodeController(Fake { listOf(CodeSession(id = "a", status = CodeStatus.RUNNING)) }, sc)
        c.openSession("a")
        assertFalse(c.view.value!!.canFinish)
    }

    @Test
    fun aLooserModeIsSentConfirmedAndFullAutoWaitsForThePhone() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE)) }
        b.modeResult = { io.github.enricof64.eri.shared.history.CodeModeResult(status = "approval_pending", approvalId = "ap2") }
        val c = CodeController(b, sc)
        c.openSession("a")
        c.changeMode("full_auto", confirmed = true)
        assertEquals(listOf("full_auto:null:true"), b.modeCalls)
        val v = c.view.value!!
        assertTrue(v.modePending)
        assertTrue("full_auto" in v.pendingKeys)
    }

    @Test
    fun aProjectWithoutOpenSpecAsksBeforePlanMode() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE)) }
        var first = true
        b.modeResult = { if (first) { first = false; throw BrainApiException(422, "code.openspec_consent", "init?") } else io.github.enricof64.eri.shared.history.CodeModeResult(codeMode = "plan") }
        val c = CodeController(b, sc)
        c.openSession("a")
        c.changeMode("plan")
        assertEquals("plan", c.view.value!!.modeConsent)
        c.confirmModeConsent()
        assertEquals(listOf("plan:null:null", "plan:true:true"), b.modeCalls)
        assertEquals(null, c.view.value!!.modeConsent)
        assertEquals("plan", c.view.value!!.codeMode)
    }

    @Test
    fun aProposedPlanCanBeApprovedOrRevisedWithFeedbackOnly() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE, codeMode = "plan",
            plan = io.github.enricof64.eri.shared.history.CodePlan(state = "proposed"))) }
        val c = CodeController(b, sc)
        c.openSession("a")
        assertTrue(c.view.value!!.canReview)
        c.reviewPlan("revise", "  ")      // no feedback: nothing is sent
        assertEquals(emptyList(), b.reviews)
        c.reviewPlan("revise", "smaller steps")
        c.reviewPlan("approve")
        assertEquals(listOf("revise:smaller steps", "approve:"), b.reviews)
    }

    private class FakeTools : io.github.enricof64.eri.chatui.composer.ComposerTools {
        var released = 0
        override val canPickFiles = true
        override fun pickFiles(max: Int, onResult: (io.github.enricof64.eri.chatui.composer.PickResult) -> Unit) {
            onResult(io.github.enricof64.eri.chatui.composer.PickResult.Picked(listOf(
                io.github.enricof64.eri.chat.data.PendingAttachment("p1", "/tmp/plan.md", "plan.md", "text/markdown", 5))))
        }
        override suspend fun read(a: io.github.enricof64.eri.chat.data.PendingAttachment) =
            io.github.enricof64.eri.chat.data.AttachmentBytes(a.name, a.mime, byteArrayOf(1, 2, 3))
        override fun release(items: List<io.github.enricof64.eri.chat.data.PendingAttachment>) { released += items.size }
    }

    @Test
    fun aPickedFileIsUploadedThenNamedInTheMessage() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE)) }
        val tools = FakeTools()
        val c = CodeController(b, sc)
        c.tools = tools
        c.openSession("a")
        c.pick(io.github.enricof64.eri.chatui.composer.PickKind.FILES)
        assertEquals(1, c.pending.value.size)
        assertTrue(c.send(""))                      // a files-only message
        assertEquals(listOf("plan.md"), b.uploaded)
        assertEquals(listOf(listOf("plan.md")), b.attached)
        assertEquals(listOf("prompt:(attachments)"), b.sent)
        assertTrue(c.pending.value.isEmpty())
        assertEquals(1, tools.released)
    }

    @Test
    fun theChangesTabParsesTheDiffAndFollowsTheRun() {
        val sc = scope()
        var diff = "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1,1 +1,2 @@\n keep\n+new\n"
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE)) }
        b.diffResult = { io.github.enricof64.eri.shared.history.CodeDiff(diff = diff) }
        val c = CodeController(b, sc)
        c.openSession("a")
        c.selectTab(CodeTab.CHANGES)
        val d = c.view.value!!.diff
        assertTrue(d.loaded)
        assertEquals(listOf("a.txt"), d.files.map { it.path })
        assertEquals(1, d.files[0].added)
        b.diffResult = { throw BrainApiException(0, "network", "down") }
        c.loadDiff()
        assertTrue(c.view.value!!.diff.error)
    }

    @Test
    fun theFileBrowserListsFoldersFirstAndPreviewsOnlyWhatIsSafe() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "a", status = CodeStatus.IDLE)) }
        val c = CodeController(b, sc)
        c.openSession("a")
        c.selectTab(CodeTab.FILES)
        assertEquals(listOf(""), b.browsed)
        val locked = io.github.enricof64.eri.shared.history.CodeFileEntry("k.pem", "k.pem", "file", 10, 1, "text/plain", locked = true)
        c.open(locked)
        assertEquals("locked", (c.view.value!!.files.preview as FilePreview.Unavailable).why)
        val big = io.github.enricof64.eri.shared.history.CodeFileEntry("big", "big", "file", 5_000_000, 1, "text/plain")
        c.open(big)
        assertEquals("large", (c.view.value!!.files.preview as FilePreview.Unavailable).why)
        val md = io.github.enricof64.eri.shared.history.CodeFileEntry("r.md", "r.md", "file", 10, 1, "text/markdown")
        b.preview = { "# hi".encodeToByteArray() }
        c.open(md)
        assertTrue((c.view.value!!.files.preview as FilePreview.Text).markdown)
        c.closePreview()
        assertEquals(null, c.view.value!!.files.preview)
        b.preview = { throw BrainApiException(415, "browse.binary", "no") }
        c.open(io.github.enricof64.eri.shared.history.CodeFileEntry("x.bin", "x.bin", "file", 10, 1, "application/octet-stream"))
        assertEquals("binary", (c.view.value!!.files.preview as FilePreview.Unavailable).why)
        c.open(io.github.enricof64.eri.shared.history.CodeFileEntry("sub", "sub", "dir"))
        assertEquals(listOf("", "sub"), b.browsed)
    }

    private fun proj(path: String, git: Boolean = true, projectId: String? = null) =
        io.github.enricof64.eri.shared.history.CodeProject(path = path, git = git, projectId = projectId)

    @Test
    fun aNewPersonalSessionOnARepositoryIsAnEmptyWorktree() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "new1", status = CodeStatus.IDLE, awaitingFirstMessage = true)) }
        b.catalogResult = { io.github.enricof64.eri.shared.history.CodeCatalog(projects = listOf(proj("acme"), proj("notes", git = false))) }
        val c = CodeController(b, sc)
        c.openNew()
        assertEquals(2, c.newSession.value!!.projects.size)
        assertFalse(c.newSession.value!!.work)
        c.startOn(proj("acme"))
        val req = b.created.single()
        assertEquals("worktree", req.mode); assertEquals("acme", req.path); assertEquals("", req.task); assertEquals(null, req.projectId); assertEquals(null, req.visibility)
        assertEquals(null, c.newSession.value)
        assertEquals("new1", c.open.value)
        assertEquals("new1", c.list.value.sessions.first().id)
    }

    @Test
    fun aPlainFolderStartsDirectInThePersonalSpaceButNotInAWorkSpace() {
        val sc = scope()
        val b = Fake { listOf(CodeSession(id = "new1", status = CodeStatus.IDLE)) }
        b.catalogResult = { io.github.enricof64.eri.shared.history.CodeCatalog(projects = listOf(proj("notes", git = false))) }
        val c = CodeController(b, sc)
        c.openNew(); c.startOn(proj("notes", git = false))
        assertEquals("direct", b.created.single().mode)

        val w = Fake { listOf(CodeSession(id = "new1", status = CodeStatus.IDLE)) }
        w.catalogResult = { io.github.enricof64.eri.shared.history.CodeCatalog(projects = listOf(proj("acme", projectId = "pr_1"), proj("notes", git = false))) }
        val cw = CodeController(w, sc)
        cw.openNew()
        assertTrue(cw.newSession.value!!.work)
        cw.startOn(proj("notes", git = false))          // refused: no git in a work space
        assertTrue(w.created.isEmpty())
        cw.setPrivate(true)
        cw.startOn(proj("acme", projectId = "pr_1"))
        val req = w.created.single()
        assertEquals("pr_1", req.projectId); assertEquals("private", req.visibility); assertEquals("worktree", req.mode)
    }

    @Test
    fun aRefusedStartKeepsThePageAndShowsTheReason() {
        val sc = scope()
        val b = object : CodeBackend by Fake({ emptyList() }) {
            override suspend fun catalog() = io.github.enricof64.eri.shared.history.CodeCatalog(projects = listOf(proj("acme")))
            override suspend fun create(body: io.github.enricof64.eri.shared.history.CodeCreateRequest): CodeSession = throw BrainApiException(409, "code.state", "disk is full")
        }
        val c = CodeController(b, sc)
        c.openNew(); c.startOn(proj("acme"))
        assertEquals("disk is full", c.newSession.value!!.createError)
        assertFalse(c.newSession.value!!.creating)
    }
}
