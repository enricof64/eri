// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeAccess
import io.github.enricof64.eri.chat.code.CodeApprovalUi
import io.github.enricof64.eri.chat.code.CodeApprovals
import io.github.enricof64.eri.chat.code.CodeMode
import io.github.enricof64.eri.chat.code.CodeNotice
import io.github.enricof64.eri.chat.code.CodePage
import io.github.enricof64.eri.chat.code.CodeSessionSource
import io.github.enricof64.eri.chat.code.CodeSource
import io.github.enricof64.eri.chat.code.CodeTab
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeCheckResult
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeFinishRequest
import io.github.enricof64.eri.shared.history.CodeFinishResult
import io.github.enricof64.eri.shared.history.CodeConnection
import io.github.enricof64.eri.shared.history.CodeForgeCaps
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.CodeProjectList
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.consumeAsFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.
class FakeCode : CodeSource {
    var forbidden = false
    var approver = true
    val created = mutableListOf<CodeCreateRequest>()
    val messages = mutableListOf<Pair<String, String>>()
    val finishes = mutableListOf<CodeFinishRequest>()
    val decisions = mutableListOf<Triple<String, String, String>>()
    val streamFrom = mutableListOf<Int>()
    var session = CodeSession(id = "s1", path = "demo-app", title = "Add a slugify helper", status = "running",
        branch = "eri/code/demo", mode = "worktree", check = "pytest -q")
    var snapshot = listOf<JsonObject>()
    var live = Channel<JsonObject?>(Channel.UNLIMITED)
    var forges = mapOf<String, CodeForgeCaps>()
    /** null = the default (the plain folders of [projects]). */
    var catalog: io.github.enricof64.eri.shared.history.CodeCatalog? = null
    /** null = no catalogAll (older server); otherwise the unified catalog. */
    var catalogAll: io.github.enricof64.eri.shared.history.CodeCatalogAll? = null

    private fun guard() { if (forbidden) throw BrainApiException(403, "code.forbidden", "owner only") }

    override suspend fun sessions(): List<CodeSession> { guard(); return listOf(session) }
    /** > 0: the session call hangs this long (a runner that does not answer). */
    var sessionDelayMs = 0L
    override suspend fun session(id: String): CodeSession {
        guard()
        if (sessionDelayMs > 0) kotlinx.coroutines.delay(sessionDelayMs)
        return session
    }
    override suspend fun projects() = CodeProjectList(results = listOf(
        CodeProject("demo-app", git = true, kind = "repo", branch = "main", dirty = false),
        CodeProject("notes", git = false)))
    /** SPEC §125: non-null = this list instead of the default one. */
    var modelList: CodeModelList? = null
    val modelChanges = mutableListOf<io.github.enricof64.eri.shared.history.CodeModelChangeRequest>()
    /** Non-null: the model change answers this error (409 busy, 422, 402). */
    var modelRefusal: BrainApiException? = null
    override suspend fun setModel(id: String, body: io.github.enricof64.eri.shared.history.CodeModelChangeRequest): CodeSession {
        modelRefusal?.let { throw it }
        modelChanges += body
        val m = body.model ?: session.modelInfo?.model ?: session.model.orEmpty()
        session = session.copy(model = m, modelInfo = io.github.enricof64.eri.shared.history.CodeModelRef(
            id = m, model = m, label = "Label of $m", reasoning = body.reasoning))
        return session
    }
    override suspend fun models() = modelList ?: CodeModelList(listOf(
        CodeModelInfo("local-coder", codeRoles = listOf("executor", "planner")),
        CodeModelInfo("cloud-model", paid = true, codeRoles = listOf("executor"), costNote = "Billed per token.")),
        mapOf("code_executor" to "local-coder"))
    override suspend fun capabilities() = CodeCapabilities(forges)
    override suspend fun catalog() = catalog ?: io.github.enricof64.eri.shared.history.CodeCatalog(projects = projects().results)
    override suspend fun catalogAll() = catalogAll
    /** SPEC §147: the checkouts asked and the answer. */
    val checkouts = mutableListOf<String>()
    var checkoutAnswer: io.github.enricof64.eri.shared.history.CodeCheckout? = null
    override suspend fun checkout(projectId: String): io.github.enricof64.eri.shared.history.CodeCheckout? {
        checkouts += projectId; return checkoutAnswer
    }
    override suspend fun create(body: CodeCreateRequest): CodeSession { created += body; return session }
    override suspend fun snapshot(id: String, after: Int) = CodeEventsSnapshot(snapshot.size, snapshot)
    override fun events(id: String, after: Int): Flow<JsonObject?> { streamFrom += after; val ch = live; return ch.consumeAsFlow() }
    override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) {
        messages += text to delivery; sentAttachments = attachments
    }
    /** SPEC §25.18: the phone files and what a message carried. */
    val uploads = mutableListOf<Pair<String, ByteArray>>()
    var fileData = ByteArray(0)
    var sentAttachments = emptyList<String>()
    override suspend fun uploadFile(id: String, name: String, bytes: ByteArray): JsonObject {
        uploads += name to bytes; return JsonObject(emptyMap())
    }
    override suspend fun fileBytes(id: String, name: String): ByteArray = fileData
    override suspend fun resume(id: String) {}
    override suspend fun abort(id: String) {}
    val compacts = mutableListOf<String>()
    /** Non-null: «compact» answers 409 with this code. */
    var compactRefusal: String? = null
    override suspend fun compact(id: String) {
        compactRefusal?.let { throw BrainApiException(409, it, "refused") }
        compacts += id
    }
    /** SPEC §27.10: `!<command>` calls (id, command). */
    val directExecCalls = mutableListOf<Pair<String, String>>()
    var directExecAnswer: JsonObject = JsonObject(mapOf("output" to kotlinx.serialization.json.JsonPrimitive("ok\n")))
    /** Non-null: «direct-exec» answers with this refusal instead (403 code.direct_exec_*). */
    var directExecRefusal: BrainApiException? = null
    override suspend fun directExec(id: String, command: String): JsonObject {
        directExecCalls += id to command
        directExecRefusal?.let { throw it }
        return directExecAnswer
    }
    override suspend fun diff(id: String) = CodeDiff(diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x\n+y\n")
    override suspend fun check(id: String) = CodeCheckResult(true, 0, "2 passed")
    override suspend fun finish(id: String, body: CodeFinishRequest): CodeFinishResult {
        finishes += body
        return if (body.action == "pr") CodeFinishResult(status = "approval_pending", approvalId = "ap-pr")
        else CodeFinishResult(action = body.action, commit = "abc")
    }
    override suspend fun delete(id: String) {}
    var approvalStatus = "pending"
    override suspend fun approval(approvalId: String): ApprovalRequest {
        if (!approver) throw BrainApiException(403, "approvals.forbidden", "not an approver")
        return ApprovalRequest(id = approvalId, status = approvalStatus, expires = 4_000_000_000.0, nonce = "n".repeat(32))
    }
    override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) {
        decisions += Triple(key, decision, nonce)
        if (remember) remembered += key
    }
    val remembered = mutableListOf<String>()

    // session modes (SPEC §25.16)
    var planResponse: io.github.enricof64.eri.shared.history.CodePlanResponse? = null
    val reviews = mutableListOf<Pair<String, String>>()
    var reviewAnswer: JsonObject = BrainJson.parseToJsonElement("{}").jsonObject
    val modeCalls = mutableListOf<Pair<String, Boolean?>>()
    /** The project has no OpenSpec: a switch to plan/task without consent gets 422. */
    var modeNeedsConsent = false
    override suspend fun plan(id: String) =
        planResponse ?: throw BrainApiException(404, "code.plan_none", "no plan")
    override suspend fun reviewPlan(id: String, action: String, feedback: String): JsonObject { reviews += action to feedback; return reviewAnswer }
    /** Non-null: a switch to `full_auto` answers `{status: "approval_pending"}` instead of switching at once. */
    var fullAutoApprovalId: String? = "ap-fa"
    var modeFullAutoRefused = false
    /** Server access (SPEC §27.9): answers `{status: "approval_pending", approval_id}` and records the key like brain-assist. */
    var hostApprovalId = "ap-host"
    override suspend fun hostAccess(id: String, enable: Boolean, reason: String): JsonObject {
        session = session.copy(approvals = session.approvals + ("host_access" to hostApprovalId))
        return BrainJson.parseToJsonElement("""{"status":"approval_pending","approval_id":"$hostApprovalId"}""").jsonObject
    }
    override suspend fun setCodeMode(id: String, codeMode: String, planTasks: Boolean?, openspecInit: Boolean?, confirmed: Boolean?):
        io.github.enricof64.eri.shared.history.CodeModeResult {
        modeCalls += codeMode to openspecInit
        if (modeNeedsConsent && openspecInit != true && codeMode == "plan")
            throw BrainApiException(422, "code.openspec_consent", "consent needed")
        if (codeMode == "full_auto" && modeFullAutoRefused) throw BrainApiException(409, "code.mode_full_auto", "not available")
        if (codeMode == "full_auto") {
            fullAutoApprovalId?.let { session = session.copy(approvals = session.approvals + ("full_auto" to it)) }
            return io.github.enricof64.eri.shared.history.CodeModeResult(status = "approval_pending", approvalId = fullAutoApprovalId)
        }
        val from = session.codeMode
        session = session.copy(codeMode = codeMode, codeModes = session.codeModes)
        return io.github.enricof64.eri.shared.history.CodeModeResult(codeMode, from, true, codeModes = session.codeModes.ifEmpty { listOf(codeMode) })
    }

    // new project (SPEC §112): answers in order (the last one repeats); the requests and decisions seen
    val npAnswers = ArrayDeque<io.github.enricof64.eri.shared.history.NewProjectResult>()
    val npRequests = mutableListOf<io.github.enricof64.eri.shared.history.NewProjectRequest>()
    val npDecisions = mutableListOf<Triple<String, String, String>>()
    private fun npNext() = if (npAnswers.size > 1) npAnswers.removeFirst() else npAnswers.first()
    override suspend fun newProject(body: io.github.enricof64.eri.shared.history.NewProjectRequest):
            io.github.enricof64.eri.shared.history.NewProjectResult { guard(); npRequests += body; return npNext() }
    override suspend fun newProjectStatus(key: String) = run { guard(); npNext() }
    /** null = the default: a single `gh1` connection, whatever space is asked. */
    var connectionsResult: List<CodeForgeConnection>? = null
    /** `connections(spaceId)` only, for a work space: its own connections (default: same as [connectionsResult]). */
    var spaceConnectionsResult: List<CodeForgeConnection>? = null
    val connectionsCalls = mutableListOf<String?>()
    override suspend fun connections(spaceId: String?): List<CodeForgeConnection> {
        connectionsCalls += spaceId
        val default = connectionsResult ?: listOf(
            io.github.enricof64.eri.shared.history.CodeForgeConnection(id = "gh1", provider = "github", label = "GitHub", login = "alice"))
        return if (spaceId != null) (spaceConnectionsResult ?: default) else default
    }
    override suspend fun decideApproval(approvalId: String, decision: String, nonce: String) {
        guard(); npDecisions += Triple(approvalId, decision, nonce)
    }

    // SPEC §126: the default space and the «Dove» picker
    var projectsSpaceResult: io.github.enricof64.eri.shared.history.NewProjectSpace? = null
    var spacesResult: List<io.github.enricof64.eri.shared.history.NewProjectSpace> = emptyList()
    var webBaseResult: String? = null
    override suspend fun projectsSpace() = projectsSpaceResult
    override suspend fun spaces() = spacesResult
    override suspend fun webBase() = webBaseResult
}

@OptIn(ExperimentalCoroutinesApi::class)
class CodeViewModelTest {
    private fun ev(json: String): JsonObject = BrainJson.parseToJsonElement(json).jsonObject

    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    @Test fun forbiddenProfileHidesCode() = runTest {
        val f = FakeCode().apply { forbidden = true }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.probe()
        assertEquals(CodeAccess.FORBIDDEN, vm.state.value.access)
        assertNull(vm.state.value.error)
    }

    @Test fun newSessionDefaultsAndCreate() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        var form = vm.state.value.form!!
        assertEquals("demo-app", form.project)
        assertEquals(CodeSessionSource.WORKTREE, form.mode)
        assertEquals("local-coder", form.executor)
        // a plain folder: no branch possible, so "directly in the folder"
        vm.pickProject("notes")
        assertEquals(CodeSessionSource.DIRECT, vm.state.value.form!!.mode)
        vm.pickProject("demo-app")
        vm.editForm { it.copy(executor = "cloud-model", task = "  Add a slugify helper  ", check = "pytest -q") }
        form = vm.state.value.form!!
        assertEquals(listOf("Billed per token."), form.costNotes)
        assertTrue(form.canCreate)
        vm.create()
        val sent = f.created.single()
        assertEquals("Add a slugify helper", sent.task)
        assertEquals("demo-app", sent.path)
        assertEquals("cloud-model", sent.model)
        assertEquals(CodePage.SESSION, vm.state.value.page)
        vm.home()
    }

    @Test fun aSessionOpensEmptyAndTheFirstMessageIsWrittenInside() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(status = "idle", title = "demo-app", awaitingFirstMessage = true)
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        assertEquals(io.github.enricof64.eri.chat.code.NewSessionStep.PROJECT, vm.state.value.form!!.step)
        vm.pickProject("demo-app")
        val form = vm.state.value.form!!
        assertEquals(io.github.enricof64.eri.chat.code.NewSessionStep.SOURCE, form.step)
        assertTrue(form.canCreate, "no task needed to open the session")
        vm.create()
        val sent = f.created.single()
        assertEquals("", sent.task)
        assertEquals(CodeSessionSource.WORKTREE, sent.mode)
        assertNull(sent.fetch)
        assertEquals(CodePage.SESSION, vm.state.value.page)
        assertTrue(vm.state.value.open!!.session.awaitingFirstMessage)
        vm.send("Aggiungi slugify con i test")
        assertEquals(listOf("Aggiungi slugify con i test" to "prompt"), f.messages)
        val s = vm.state.value.open!!.session
        assertEquals(false, s.awaitingFirstMessage)
        assertEquals("Aggiungi slugify con i test", s.title)
        vm.home()
    }

    // SPEC §27.10: `!<command>` — the owner's own composer bypass (PR tonight: this was built and
    // deployed server-side already; this is purely the Android client's wiring of it).
    @Test fun aLeadingBangRunsOnTheServerInsteadOfGoingToTheModel() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        assertTrue(vm.send("!ls -la"))
        assertEquals(listOf("s1" to "ls -la"), f.directExecCalls)
        assertTrue(f.messages.isEmpty(), "a ! command never goes to the model")
        assertEquals("ok\n", vm.state.value.open!!.directExecOutput)
        vm.home()
    }

    @Test fun onlyALeadingBangCounts() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(status = "idle")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        assertTrue(vm.send("deploy! ship it"))
        assertEquals(listOf("deploy! ship it" to "prompt"), f.messages)
        assertTrue(f.directExecCalls.isEmpty(), "a non-leading ! is an ordinary message")
        assertNull(vm.state.value.open!!.directExecOutput)
        vm.home()
    }

    @Test fun theBangBypassIsRefusedInAWorkSpaceSession() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(spaceId = "sp1")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        assertFalse(vm.send("!ls"), "refused: the composer text is kept, not cleared")
        assertTrue(f.directExecCalls.isEmpty())
        assertTrue(f.messages.isEmpty())
        assertTrue(CodeNotice.DirectExecSpace in notices)
        assertNull(vm.state.value.open!!.directExecOutput)
        job.cancel()
        vm.home()
    }

    @Test fun theBangBypassShowsTheServersRealRefusalReasonNotAGenericAuthError() = runTest {
        val f = FakeCode()
        f.directExecRefusal = BrainApiException(403, "code.direct_exec_host_off",
            "server tools are off in this session; turn them on first")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        vm.send("!ls")
        // the real reason lands in the result dialog — never buried behind describe()'s
        // generic isAuth ("authentication error") toast just because the status is 403
        assertEquals("server tools are off in this session; turn them on first", vm.state.value.open!!.directExecOutput)
        assertTrue(f.messages.isEmpty())
        assertTrue(notices.none { it is CodeNotice.Error })
        job.cancel()
        vm.home()
    }

    @Test fun theBangBypassNeverTitlesTheSessionOrLeavesAwaitingFirstMessage() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(status = "idle", awaitingFirstMessage = true, title = null)
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        vm.send("!echo hi")
        val s = vm.state.value.open!!.session
        assertTrue(s.awaitingFirstMessage, "a ! command is not the session's first (titling) message")
        assertNull(s.title)
        vm.home()
    }

    @Test fun sourceCanBeTheForgeRemoteOrAFreshClone() = runTest {
        val f = FakeCode()
        f.catalog = io.github.enricof64.eri.shared.history.CodeCatalog(
            projects = listOf(CodeProject("demo-app", git = true, kind = "repo", branch = "main",
                badges = io.github.enricof64.eri.shared.history.CodeBadges(github = true),
                pushTargets = listOf(io.github.enricof64.eri.shared.history.CodePushTarget("c1", "github", owner = "alice", repo = "demo-app")))),
            connections = listOf(io.github.enricof64.eri.shared.history.CodeForgeConnection("c1", "github", "GitHub")),
        )
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        vm.pickProject("demo-app")
        vm.pickSource(io.github.enricof64.eri.chat.code.CodeSourceKind.REMOTE, "c1")
        vm.create()
        val remote = f.created.last()
        assertEquals(true, remote.fetch)
        assertEquals("c1", remote.connectionId)
        assertEquals("demo-app", remote.path)
        vm.home()

        vm.newSession()
        vm.pickClone()
        var form = vm.state.value.form!!
        assertEquals(CodeSessionSource.CLONE, form.mode)
        assertEquals("c1", form.cloneConnection)
        assertTrue(!form.canCreate, "owner and repository are needed")
        vm.editForm { it.copy(cloneOwner = "alice", cloneRepo = "tool.git") }
        form = vm.state.value.form!!
        assertTrue(form.canCreate)
        vm.create()
        val clone = f.created.last()
        assertEquals(CodeSessionSource.CLONE, clone.mode)
        assertEquals("alice", clone.repoOwner)
        assertEquals("tool", clone.repoName)
        assertNull(clone.path)
        assertEquals("", clone.task)
        vm.backToProjects()
        vm.home()
    }

    @Test fun longMultilineUnicodeTaskIsSentWhole() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val task = "Aggiungi slugify(s): minuscole, trattini, accenti tolti («Perché sì» → «perche-si»).\n" +
            (0 until 30).joinToString("\n") { "- passo $it: casi limite ✓ ü ß 漢字 (solo per confronto)" }
        assertTrue(task.length > 500)
        vm.newSession()
        vm.editForm { it.copy(task = task) }
        vm.create()
        assertEquals(task, f.created.single().task)
        vm.home()
    }

    @Test fun liveSessionResumesFromLastSeqAndApproves() = runTest {
        val f = FakeCode()
        f.snapshot = listOf(
            ev("""{"seq":1,"type":"user_message","text":"Add a slugify helper"}"""),
            ev("""{"seq":2,"type":"status","status":"running"}"""),
        )
        val vm = CodeViewModel(f, { it.message ?: "?" }, now = { 1_000L })
        vm.open("s1")
        assertEquals(listOf(2), f.streamFrom)
        val o = vm.state.value.open!!
        assertEquals("Add a slugify helper", o.live.turns.single().user)

        f.session = f.session.copy(status = "waiting_approval", approvals = mapOf("r1" to "ap1"))
        f.live.send(ev("""{"seq":3,"type":"approval_pending","request_id":"r1","reason":"network","tool":"bash","args":"curl example.org"}"""))
        runCurrent()
        val ap = vm.state.value.open!!.approvals["r1"]
        assertIs<CodeApprovalUi.CanDecide>(ap)
        vm.decide("r1", approve = true)
        assertEquals(Triple("r1", "approve", "n".repeat(32)), f.decisions.single())

        // the stream drops: it reconnects from the last seq it saw
        f.live.close()
        f.live = Channel(Channel.UNLIMITED)
        advanceTimeBy(1_500)
        assertEquals(listOf(2, 3), f.streamFrom)
        vm.home()
    }

    @Test fun notAnApproverWaitsForThePhone() = runTest {
        val f = FakeCode().apply { approver = false }
        f.session = f.session.copy(status = "pending_approval", mode = "direct", approvals = mapOf(CodeApprovals.START to "ap0"))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        val o = vm.state.value.open!!
        assertEquals(listOf(CodeApprovals.START), o.pendingKeys)
        assertIs<CodeApprovalUi.WaitingPhone>(o.approvals[CodeApprovals.START])
        // nothing runs before the approval: no stream
        assertTrue(f.streamFrom.isEmpty())
        vm.home()
    }

    @Test fun diffCheckAndFinish() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(status = "idle")
        val ok = CodeForgeCaps(connected = true, usable = true, push = true, pr = true, createRepo = true)
        f.forges = mapOf("github" to ok.copy(connections = listOf(CodeConnection("c1", "Work"))),
            "forgejo" to ok.copy(connections = listOf(CodeConnection("c2", "Home"))))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        vm.selectTab(CodeTab.CHANGES)
        val d = vm.state.value.open!!.diff!!
        assertEquals("a.py", d.files.single().path)
        assertEquals(1 to 1, d.files.single().added to d.files.single().removed)
        vm.runCheck()
        assertEquals(true, vm.state.value.open!!.live.check?.ok)
        assertEquals(listOf("c1", "c2"), vm.state.value.open!!.targets("pr").map { it.connection.id })
        assertEquals("pr", vm.state.value.open!!.forgeAction)
        vm.finish("pr", "c2")
        assertEquals("c2", f.finishes.single().connectionId)
        assertTrue(vm.state.value.open!!.prPending)
        assertTrue(CodeNotice.PrRequested in notices)
        assertEquals(listOf("pr"), vm.state.value.open!!.pendingKeys)
        job.cancel()
        vm.home()
    }

    @Test fun backgroundStopsTheStreamAndForegroundResumesIt() = runTest {
        val f = FakeCode()
        f.snapshot = listOf(
            ev("""{"seq":1,"type":"user_message","text":"Add a slugify helper"}"""),
            ev("""{"seq":2,"type":"status","status":"running"}"""),
        )
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        assertEquals(listOf(2), f.streamFrom)

        // Background: stream stops
        vm.onBackground()
        assertEquals(listOf(2), f.streamFrom, "onBackground does not open a new stream")

        // Foreground: stream resumes from the last seq (a fresh channel: the old one was cancelled)
        f.live = Channel(Channel.UNLIMITED)
        vm.onForeground()
        assertEquals(listOf(2, 2), f.streamFrom)

        // Calling onForeground twice should not open a third stream
        vm.onForeground()
        assertEquals(listOf(2, 2), f.streamFrom, "onForeground twice does not open a third stream")

        vm.home()
    }

    @Test fun catalogAllLoadsWorkProjectsAndFiltersPersonalFolders() = runTest {
        val f = FakeCode()
        f.catalogAll = io.github.enricof64.eri.shared.history.CodeCatalogAll(
            projects = listOf(
                io.github.enricof64.eri.shared.history.CodeUnifiedProject(
                    id = "pr_acme", name = "Acme Web", slug = "acme-web", primary = "https://forge.example/acme/web",
                    space = io.github.enricof64.eri.shared.history.CodeSpaceRef("w_team", "Team", "work"),
                    codePaths = listOf("acme-web"),
                    folders = listOf(
                        io.github.enricof64.eri.shared.history.CodeFolderRow("demo-app", branch = "main", dirty = false, git = true, kind = "repo")
                    )
                )
            ),
            unlinked = listOf(
                io.github.enricof64.eri.shared.history.CodeFolderRow("notes", branch = null, dirty = false, git = false, kind = "folder")
            ),
            spaces = listOf(
                io.github.enricof64.eri.shared.history.CodeSpaceRef("w_team", "Team", "work")
            )
        )
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        var form = vm.state.value.form!!
        // unified catalog loaded: should show work projects
        assertEquals(1, form.unified.size)
        assertEquals("pr_acme", form.unified.single().id)
        // personal projects filtered to only unlinked
        assertEquals(listOf("notes"), form.projects.map { it.path })
        vm.home()

        // catalogAll null: behaves as before (older server)
        val f2 = FakeCode().apply { catalogAll = null }
        val vm2 = CodeViewModel(f2, { it.message ?: "?" })
        vm2.newSession()
        form = vm2.state.value.form!!
        assertEquals(0, form.unified.size, "unified should be empty when catalogAll is null")
        assertEquals(2, form.projects.size, "personal projects should not be filtered")
        vm2.home()
    }

    private fun np(status: String, sessionId: String? = null, approval: io.github.enricof64.eri.shared.model.ApprovalCard? = null,
                   error: String? = null) = io.github.enricof64.eri.shared.history.NewProjectResult(
        key = "np_1", status = status, kind = "fork", sessionId = sessionId, approval = approval, error = error,
        folder = "tool", approvalId = approval?.id)

    @Test fun newProjectLocalDoneWithoutApproval() = runTest {
        val f = FakeCode().apply { npAnswers += np("done") }
        val vm = CodeViewModel(f, { it.message ?: "?" }).apply { newProjectPollMs = 0 }
        vm.openNewProject()
        assertEquals("gh1", vm.state.value.newProject!!.form.connectionId)
        vm.editNewProject { it.copy(kind = io.github.enricof64.eri.shared.history.NewProjectKind.LOCAL, name = "notes") }
        vm.submitNewProject()
        val ui = vm.state.value.newProject!!
        // the sheet stays open on "done": no sessionId here, so there is nothing to follow into
        assertEquals(io.github.enricof64.eri.shared.history.NewProjectPhase.DONE, ui.phase)
        val sent = f.npRequests.single()
        assertEquals("local", sent.kind)
        assertNull(sent.connectionId)
        vm.closeNewProject()
        assertNull(vm.state.value.newProject)
    }

    @Test fun newProjectInvalidFormIsNotSent() = runTest {
        val f = FakeCode().apply { npAnswers += np("done") }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.openNewProject()
        vm.editNewProject { it.copy(kind = io.github.enricof64.eri.shared.history.NewProjectKind.FORK, sourceUrl = "") }
        vm.submitNewProject()
        assertEquals(io.github.enricof64.eri.shared.history.NewProjectFormError.SOURCE_REQUIRED,
            vm.state.value.newProject!!.formError)
        assertTrue(f.npRequests.isEmpty())
    }

    @Test fun newProjectForkApprovalThenDoneOpensSession() = runTest {
        val card = io.github.enricof64.eri.shared.model.ApprovalCard(id = "ap1", title = "Fork acme/tool?", status = "pending",
            canApprove = true, nonce = "n".repeat(32))
        val f = FakeCode().apply { npAnswers += np("approval_pending", approval = card) }
        val vm = CodeViewModel(f, { it.message ?: "?" }).apply { newProjectPollMs = 1_000 }
        vm.openNewProject()
        vm.editNewProject { it.copy(kind = io.github.enricof64.eri.shared.history.NewProjectKind.FORK,
            sourceUrl = "https://github.test/acme/tool", openSession = true, task = "Read the plan") }
        vm.submitNewProject()
        var ui = vm.state.value.newProject!!
        assertEquals(io.github.enricof64.eri.shared.history.NewProjectPhase.APPROVAL, ui.phase)
        assertEquals("ap1", ui.approval!!.id)
        vm.decideNewProjectApproval(true)
        assertEquals(listOf(Triple("ap1", "approve", "n".repeat(32))), f.npDecisions)
        // the poll sees it done; the same body sent again brings the first session
        f.npAnswers.clear(); f.npAnswers += np("done"); f.npAnswers += np("done", sessionId = "s1")
        advanceTimeBy(1_500)
        runCurrent()
        assertEquals(2, f.npRequests.size)
        assertEquals(f.npRequests[0], f.npRequests[1])
        assertEquals("tool", f.npRequests[0].name)
        // the sheet stays open on "done": the result card, not an auto-close/auto-open
        ui = vm.state.value.newProject!!
        assertEquals(io.github.enricof64.eri.shared.history.NewProjectPhase.DONE, ui.phase)
        assertEquals("s1", ui.result?.sessionId)
        // «Apri sessione» closes the sheet and follows it
        vm.openCreatedSession()
        assertNull(vm.state.value.newProject)
        assertEquals(CodePage.SESSION, vm.state.value.page)
        vm.home()
    }

    @Test fun newProjectErrorShowsMessageAndRetries() = runTest {
        val f = FakeCode().apply { npAnswers += np("error", error = "code.forge_scope: the token cannot create forks") }
        val vm = CodeViewModel(f, { it.message ?: "?" }).apply { newProjectPollMs = 0 }
        vm.openNewProject()
        vm.editNewProject { it.copy(kind = io.github.enricof64.eri.shared.history.NewProjectKind.FORK,
            sourceUrl = "https://github.test/acme/tool") }
        vm.submitNewProject()
        var ui = vm.state.value.newProject!!
        assertEquals(io.github.enricof64.eri.shared.history.NewProjectPhase.ERROR, ui.phase)
        assertEquals("code.forge_scope: the token cannot create forks", ui.error)
        f.npAnswers.clear(); f.npAnswers += np("done")
        vm.submitNewProject()
        ui = vm.state.value.newProject!!
        assertEquals(io.github.enricof64.eri.shared.history.NewProjectPhase.DONE, ui.phase)
        assertEquals(2, f.npRequests.size)
    }

    // SPEC §126: the default space, the «Dove» picker, and the unlinked-connection hint

    @Test fun openNewProjectLoadsTheDefaultWorkSpaceAndItsOwnConnections() = runTest {
        val f = FakeCode().apply {
            npAnswers += np("done")
            projectsSpaceResult = io.github.enricof64.eri.shared.history.NewProjectSpace(id = "ws_1", kind = "work", name = "Acme")
            spacesResult = listOf(
                io.github.enricof64.eri.shared.history.NewProjectSpace(id = "personal:alice", kind = "personal", name = "Personale"),
                io.github.enricof64.eri.shared.history.NewProjectSpace(id = "ws_1", kind = "work", name = "Acme"))
            spaceConnectionsResult = listOf(
                io.github.enricof64.eri.shared.history.CodeForgeConnection(id = "ws1", provider = "github", label = "Acme org", login = "acme"))
        }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.openNewProject()
        val ui = vm.state.value.newProject!!
        assertEquals("ws_1", ui.form.spaceId)
        assertEquals("ws1", ui.form.connectionId)
        // the work space's own connections, AND the personal ones (to spot which ones are not linked)
        assertEquals(listOf("ws_1", null), f.connectionsCalls)
        assertTrue(ui.showSpaceRow)
        // one personal connection ("gh1") is not usable in Acme (no shared provider+login)
        assertEquals(listOf("gh1"), ui.unlinkedConnections.map { it.id })
        assertTrue(ui.showUnlinkedHint)
    }

    @Test fun selectNewProjectSpaceReloadsConnectionsAndResetsTheChosenOne() = runTest {
        val f = FakeCode().apply {
            spacesResult = listOf(
                io.github.enricof64.eri.shared.history.NewProjectSpace(id = "personal:alice", kind = "personal", name = "Personale"),
                io.github.enricof64.eri.shared.history.NewProjectSpace(id = "ws_1", kind = "work", name = "Acme"))
            spaceConnectionsResult = listOf(
                io.github.enricof64.eri.shared.history.CodeForgeConnection(id = "ws1", provider = "github", label = "Acme org", login = "acme"))
        }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.openNewProject() // defaults to personal: no projectsSpace() answer
        assertEquals("gh1", vm.state.value.newProject!!.form.connectionId)
        vm.selectNewProjectSpace("ws_1")
        val ui = vm.state.value.newProject!!
        assertEquals("ws_1", ui.form.spaceId)
        assertEquals("ws1", ui.form.connectionId)
        assertTrue(f.connectionsCalls.contains("ws_1"))
    }

    @Test fun oneSpaceHidesTheDoveRow() = runTest {
        val f = FakeCode() // spacesResult empty by default: older server / spaces disabled
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.openNewProject()
        assertEquals(false, vm.state.value.newProject!!.showSpaceRow)
    }

    @Test fun connectionNotLinkedErrorShowsTheHintWithoutLosingTheForm() = runTest {
        // simulate the 422 the server answers when the chosen connection is not linked to the space
        val f = object : CodeSource by FakeCode() {
            override suspend fun newProject(body: io.github.enricof64.eri.shared.history.NewProjectRequest) =
                throw BrainApiException(422, "code.connection_not_linked", "not linked to Acme")
        }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.openNewProject()
        vm.editNewProject { it.copy(kind = io.github.enricof64.eri.shared.history.NewProjectKind.LOCAL, name = "notes") }
        vm.submitNewProject()
        val ui = vm.state.value.newProject!!
        assertEquals(io.github.enricof64.eri.shared.history.NewProjectPhase.FORM, ui.phase)
        assertTrue(ui.connectionNotLinked)
    }

    // SPEC §147: «File» browses the open session's workspace through the source, read-only
    @Test fun filesTabBrowsesTheSessionWorkspace() = runTest {
        val asked = mutableListOf<Pair<String, String>>()
        val base = FakeCode()
        base.session = base.session.copy(id = "c0ffee00", spaceId = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0")
        val f = object : CodeSource by base {
            override suspend fun files(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String):
                io.github.enricof64.eri.shared.history.CodeFileList {
                asked += src.id to path
                return io.github.enricof64.eri.shared.history.CodeFileList(path = path, entries = listOf(
                    io.github.enricof64.eri.shared.history.CodeFileEntry(name = "README.md", path = "README.md")))
            }
        }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("c0ffee00")
        assertTrue(CodeTab.FILES in vm.state.value.open!!.tabs)
        vm.selectTab(CodeTab.FILES)
        assertEquals(CodeTab.FILES, vm.state.value.open!!.tab)
        val src = vm.filesSource()!!
        assertEquals("ws_01JABCDEFGHJKMNPQRSTVWXYZ0", src.space)
        assertEquals("README.md", vm.browseFiles(src, "").entries.single().name)
        assertEquals(listOf("c0ffee00" to ""), asked)
    }
}

// ── SPEC §771: a QuERI session driven from the phone ─────────────────────────

private const val CLI_ID = "cli-aaaaaaaaaaaaaaaaaaaaaaaa"

private class FakeRemoteCode : CodeSource by FakeCode() {
    var enabled = true
    var machine = io.github.enricof64.eri.shared.history.RemoteMachine(
        id = "m_" + "a".repeat(20), name = "mac", armed = true, online = true, session = CLI_ID, state = "idle", mode = "plan", readOnly = false)
    val sent = mutableListOf<JsonObject>()
    val revoked = mutableListOf<String>()
    val frames = Channel<io.github.enricof64.eri.shared.history.RemoteFrame?>(Channel.UNLIMITED)
    override suspend fun remoteConfig() = io.github.enricof64.eri.shared.history.RemoteConfig(enabled = enabled, canDrive = true)
    override suspend fun remoteMachines() = if (enabled) listOf(machine) else emptyList()
    override suspend fun remoteMessage(machineId: String, body: JsonObject): io.github.enricof64.eri.shared.history.RemoteSent {
        sent += body
        return io.github.enricof64.eri.shared.history.RemoteSent(id = "r_1", status = "queued")
    }
    override suspend fun remoteRevoke(machineId: String) { revoked += machineId }
    override fun cliStream(id: String, after: Int): Flow<io.github.enricof64.eri.shared.history.RemoteFrame?> = frames.consumeAsFlow()
}

@OptIn(ExperimentalCoroutinesApi::class)
class CodeRemoteViewModelTest {
    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    private fun open(f: FakeRemoteCode): CodeViewModel {
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.openCli(CodeSession(id = CLI_ID, origin = "cli", readOnly = true))
        return vm
    }

    @Test fun nothingChangesWhenTheServerDoesNotOfferRemoteControl() = runTest {
        val vm = open(FakeRemoteCode().apply { enabled = false })
        assertEquals(io.github.enricof64.eri.shared.history.RemoteView.OFF, vm.state.value.cli!!.remote.view)
        vm.cliSend("hello")
        assertTrue(vm.state.value.cli!!.remote.machine == null)
    }

    @Test fun aSessionOfAReadyMachineCanBeDriven() = runTest {
        val f = FakeRemoteCode()
        val vm = open(f)
        val r = vm.state.value.cli!!.remote
        assertTrue(r.ready)
        assertEquals("plan", r.mode)
        vm.cliSend("  run the tests ")
        assertEquals("prompt", (f.sent.single()["kind"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertEquals("run the tests", (f.sent.single()["text"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertEquals("queued", vm.state.value.cli!!.remote.lastStatus)
        vm.cliSend("   ")
        assertEquals(1, f.sent.size, "an empty message is not sent")
    }

    @Test fun stopAndModeAreClosedMessagesAndFullAutoCarriesTheConfirmation() = runTest {
        val f = FakeRemoteCode()
        val vm = open(f)
        vm.cliStop()
        vm.cliSetMode("full_auto")
        vm.cliSetMode("bypass")
        assertEquals(listOf("interrupt", "mode"), f.sent.map { (it["kind"] as kotlinx.serialization.json.JsonPrimitive).content })
        assertEquals("true", (f.sent[1]["auto_confirmed"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertEquals("full_auto", vm.state.value.cli!!.remote.mode)
    }

    @Test fun anApprovalRequestArrivesOnTheStreamAndIsAnswered() = runTest {
        val f = FakeRemoteCode()
        val vm = open(f)
        vm.attachCli()
        f.frames.send(io.github.enricof64.eri.shared.history.RemoteFrame.State("waiting", "plan", "mac", online = true, canDrive = true))
        f.frames.send(io.github.enricof64.eri.shared.history.RemoteFrame.Request(
            io.github.enricof64.eri.shared.history.RemoteRequest(id = "q_" + "1".repeat(20), command = "git push", status = "open", expiresIn = 45)))
        f.frames.send(io.github.enricof64.eri.shared.history.RemoteFrame.Mirror(
            io.github.enricof64.eri.shared.history.CodeCliEvent(id = "e1", seq = 0, kind = "message")))
        val r = vm.state.value.cli!!.remote
        assertEquals("waiting", r.state)
        assertEquals(1, r.requests.size)
        assertEquals(1, vm.state.value.cli!!.events.size)
        vm.cliAnswer("q_" + "1".repeat(20), allow = true, remember = true)
        assertTrue(vm.state.value.cli!!.remote.requests.isEmpty(), "the card goes at once")
        val body = f.sent.last()
        assertEquals("answer", (body["kind"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertEquals("allow", (body["decision"] as kotlinx.serialization.json.JsonPrimitive).content)
        vm.detachCli()
    }

    @Test fun disconnectRevokesAndThePageListsTheMachines() = runTest {
        val f = FakeRemoteCode()
        val vm = open(f)
        vm.refreshMachines()
        assertEquals(1, vm.state.value.machines.size)
        vm.openMachines()
        assertTrue(vm.state.value.machinesOpen)
        vm.disconnectMachine(f.machine.id)
        assertEquals(listOf(f.machine.id), f.revoked)
        vm.closeMachines()
        assertFalse(vm.state.value.machinesOpen)
    }

    @Test fun aRequestPastItsTimeLeavesTheList() = runTest {
        val r = io.github.enricof64.eri.chatui.code.CliRemote(
            view = io.github.enricof64.eri.shared.history.RemoteView.READY,
            requests = listOf(io.github.enricof64.eri.chatui.code.CliRequest(
                io.github.enricof64.eri.shared.history.RemoteRequest(id = "q_1", status = "open", expiresIn = 45), receivedAt = 1_000)))
        assertEquals(1, r.expire(1_000 + 44_000).requests.size)
        assertEquals(0, r.expire(1_000 + 46_000).requests.size)
    }
}
