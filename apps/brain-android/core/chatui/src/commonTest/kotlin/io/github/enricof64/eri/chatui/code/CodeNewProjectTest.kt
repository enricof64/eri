package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFileSource
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeSpaceProject
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.history.NewProjectFormError
import io.github.enricof64.eri.shared.history.NewProjectKind
import io.github.enricof64.eri.shared.history.NewProjectPhase
import io.github.enricof64.eri.shared.history.NewProjectRequest
import io.github.enricof64.eri.shared.history.NewProjectResult
import io.github.enricof64.eri.shared.history.NewProjectSpace
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC 499: clone from a forge and «New project» in the shared controller, the same server calls as Android. */
@OptIn(ExperimentalCoroutinesApi::class)
class CodeNewProjectTest {
    private class Fake : CodeBackend {
        var catalogResult = CodeCatalog()
        val created = mutableListOf<CodeCreateRequest>()
        val posted = mutableListOf<NewProjectRequest>()
        val decided = mutableListOf<String>()
        val connectionAsks = mutableListOf<String?>()
        var postResult: () -> NewProjectResult = { NewProjectResult(key = "k1", status = "done") }
        var statusResults = ArrayDeque<NewProjectResult>()
        var postError: Throwable? = null
        var spaces: List<NewProjectSpace> = emptyList()
        var defaultSpace: NewProjectSpace? = null
        var conns: Map<String?, List<CodeForgeConnection>> = emptyMap()

        override suspend fun catalog() = catalogResult
        override suspend fun create(body: CodeCreateRequest): CodeSession {
            created += body
            return CodeSession(id = "new1", mode = body.mode, status = CodeStatus.IDLE, awaitingFirstMessage = true)
        }
        override suspend fun connections(spaceId: String?): List<CodeForgeConnection> { connectionAsks += spaceId; return conns[spaceId].orEmpty() }
        override suspend fun newProject(body: NewProjectRequest): NewProjectResult { postError?.let { throw it }; posted += body; return postResult() }
        override suspend fun newProjectStatus(key: String): NewProjectResult = statusResults.removeFirstOrNull() ?: postResult()
        override suspend fun decideApproval(approvalId: String, decision: String, nonce: String) { decided += "$approvalId:$decision:$nonce" }
        override suspend fun projectsSpace() = defaultSpace
        override suspend fun spaces() = spaces

        override suspend fun sessions() = emptyList<CodeSession>()
        override suspend fun session(id: String) = CodeSession(id = id, status = CodeStatus.IDLE)
        override suspend fun snapshot(id: String, after: Int) = CodeEventsSnapshot(0, emptyList())
        override fun events(id: String, after: Int): Flow<JsonObject?> = emptyFlow()
        override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) {}
        override suspend fun uploadFile(id: String, name: String, bytes: ByteArray) {}
        override suspend fun models() = emptyList<CodeModelInfo>()
        override suspend fun setModel(id: String, model: String?, reasoning: String?) = CodeSession(id = id)
        override suspend fun diff(id: String) = CodeDiff()
        override suspend fun files(src: CodeFileSource, path: String) = CodeFileList(path = path)
        override suspend fun filePreview(src: CodeFileSource, path: String) = ByteArray(0)
        override suspend fun abort(id: String) {}
        override suspend fun resume(id: String) {}
        override suspend fun approval(approvalId: String) = ApprovalRequest(id = approvalId, status = "pending")
        override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) {}
    }

    private fun scope() = TestScope(UnconfinedTestDispatcher())
    private fun gate(result: Boolean?) = object : ApprovalGate { override suspend fun unlock(title: String) = result }
    private val gh = CodeForgeConnection(id = "c1", provider = "github", label = "GitHub", login = "enrico")

    // ── clone ───────────────────────────────────────────────────────────────

    @Test
    fun ownerAndRepositoryAreValidatedLikeAndroid() {
        assertTrue(CodeRules.validOwnerOrRepo("acme"))
        assertTrue(CodeRules.validOwnerOrRepo(" tool.git "))
        assertFalse(CodeRules.validOwnerOrRepo(""))
        assertFalse(CodeRules.validOwnerOrRepo("-x"))
        assertFalse(CodeRules.validOwnerOrRepo("a/b"))
        val ok = CloneForm(connection = "c1", owner = "acme", repo = "tool")
        assertTrue(CodeRules.cloneValid(ok, listOf(gh)))
        assertFalse(CodeRules.cloneValid(ok.copy(connection = "gone"), listOf(gh)))
        assertFalse(CodeRules.cloneValid(ok.copy(connection = null), listOf(gh)))
        assertFalse(CodeRules.cloneValid(ok.copy(repo = "a b"), listOf(gh)))
    }

    @Test
    fun cloneRequestCarriesTheConnectionAndDropsDotGit() {
        val r = CodeRules.cloneRequest(CloneForm("c1", " acme ", "tool.git"), work = false, private = true)
        assertEquals("clone", r.mode)
        assertEquals("c1", r.connectionId)
        assertEquals("acme", r.repoOwner)
        assertEquals("tool", r.repoName)
        assertEquals("", r.task)
        assertNull(r.projectId)
        assertNull(r.visibility)
        val w = CodeRules.cloneRequest(CloneForm("c1", "acme", "tool", workProject = "p9"), work = true, private = true)
        assertEquals("p9", w.projectId)
        assertEquals("private", w.visibility)
    }

    @Test
    fun cloneStartsAnEmptySessionAndOpensIt() {
        val sc = scope()
        val b = Fake().apply { catalogResult = CodeCatalog(connections = listOf(gh)) }
        val c = CodeController(b, sc)
        c.openNew()
        assertEquals(listOf(gh), c.newSession.value?.connections)
        c.openClone()
        // the only connection is picked for the person
        assertEquals("c1", c.newSession.value?.clone?.connection)
        assertFalse(c.newSession.value!!.canClone)
        c.startClone()
        assertTrue(b.created.isEmpty())
        c.editClone { it.copy(owner = "acme", repo = "tool") }
        assertTrue(c.newSession.value!!.canClone)
        c.startClone()
        assertEquals(1, b.created.size)
        assertEquals("clone", b.created[0].mode)
        assertEquals("tool", b.created[0].repoName)
        assertNull(c.newSession.value)
        assertEquals("new1", c.open.value)
    }

    @Test
    fun aWorkProjectPrefillsTheCloneAndIsRequired() {
        val sc = scope()
        val wp = CodeSpaceProject(id = "p9", name = "Tool", primary = "https://github.com/acme/tool.git", clone = true)
        val b = Fake().apply { catalogResult = CodeCatalog(connections = listOf(gh), spaceProjects = listOf(wp)) }
        val c = CodeController(b, sc)
        c.openNew()
        assertTrue(c.newSession.value!!.work)
        assertEquals(listOf(wp), c.newSession.value!!.clonable)
        c.openClone(wp)
        val f = c.newSession.value!!.clone!!
        assertEquals("acme", f.owner)
        assertEquals("tool", f.repo)
        assertEquals("p9", f.workProject)
        c.startClone()
        assertEquals("p9", b.created.single().projectId)
        // a work space without the project picked cannot clone
        val c2 = CodeController(b, sc)
        c2.openNew()
        c2.openClone()
        c2.editClone { it.copy(connection = "c1", owner = "acme", repo = "tool") }
        assertFalse(c2.newSession.value!!.canClone)
    }

    @Test
    fun aRefusedCloneShowsTheServersReasonAndStays() {
        val sc = scope()
        val inner = Fake().apply { catalogResult = CodeCatalog(connections = listOf(gh)) }
        val b = object : CodeBackend by inner {
            override suspend fun create(body: CodeCreateRequest): CodeSession = throw BrainApiException(422, "code.repo", "repo not found")
        }
        val c = CodeController(b, sc)
        c.openNew()
        c.openClone()
        c.editClone { it.copy(owner = "acme", repo = "nope") }
        c.startClone()
        val n = c.newSession.value!!
        assertEquals("repo not found", n.createError)
        assertFalse(n.creating)
        assertNotNull(n.clone)
    }

    // ── new project ─────────────────────────────────────────────────────────

    @Test
    fun theDefaultSpaceAndItsConnectionsLoad() {
        val sc = scope()
        val b = Fake().apply {
            defaultSpace = NewProjectSpace(id = "ws_1", kind = "work", name = "Team")
            spaces = listOf(NewProjectSpace(id = "personal", kind = "personal"), NewProjectSpace(id = "ws_1", kind = "work", name = "Team"))
            conns = mapOf("ws_1" to listOf(gh), null to listOf(gh.copy(id = "c0")))
        }
        val c = CodeController(b, sc)
        c.openNewProject()
        val np = c.newProject.value!!
        assertEquals("ws_1", np.form.spaceId)
        assertEquals("c1", np.form.connectionId)
        assertTrue(np.showSpaceRow)
        assertEquals(listOf("c0"), np.personalConnections.map { it.id })
        c.selectNewProjectSpace("personal")
        assertEquals("c0", c.newProject.value!!.form.connectionId)
    }

    @Test
    fun theFormIsValidatedBeforeAnythingIsSent() {
        val sc = scope()
        val b = Fake()
        val c = CodeController(b, sc)
        c.openNewProject()
        c.submitNewProject()
        assertEquals(NewProjectFormError.NAME_REQUIRED, c.newProject.value!!.formError)
        assertTrue(b.posted.isEmpty())
        c.editNewProject { it.copy(kind = NewProjectKind.LOCAL, name = "my-app") }
        assertNull(c.newProject.value!!.formError)
    }

    @Test
    fun aCreationWaitsForTheApprovalThenIsDoneAndOpensItsSession() {
        val sc = scope()
        val card = ApprovalCard(id = "ap1", nonce = "n1", canApprove = true, text = "Create acme/my-app")
        val b = Fake().apply {
            postResult = { NewProjectResult(key = "k1", status = "approval_pending", approval = card) }
            statusResults = ArrayDeque(listOf(
                NewProjectResult(key = "k1", status = "approval_pending"),
                NewProjectResult(key = "k1", status = "done", sessionId = "s7"),
            ))
        }
        val c = CodeController(b, sc, gate = gate(true))
        c.newProjectPollMs = 0
        c.openNewProject()
        c.editNewProject { it.copy(kind = NewProjectKind.LOCAL, name = "my-app", openSession = true) }
        c.submitNewProject()
        assertEquals("local", b.posted.single().kind)
        val np = c.newProject.value!!
        assertEquals(NewProjectPhase.DONE, np.phase)
        assertEquals("s7", np.result?.sessionId)
        c.openCreatedSession()
        assertNull(c.newProject.value)
        assertEquals("s7", c.open.value)
    }

    @Test
    fun approvingNeedsTheDeviceUnlock() {
        val card = ApprovalCard(id = "ap1", nonce = "n1", canApprove = true, text = "Create acme/my-app")
        fun pending() = Fake().apply { postResult = { NewProjectResult(key = "k1", status = "approval_pending", approval = card) } }

        // unlocked: the decision goes out
        val sc = scope()
        val b = pending()
        val c = CodeController(b, sc, gate = gate(true))
        c.newProjectPollMs = 0
        c.openNewProject()
        c.editNewProject { it.copy(kind = NewProjectKind.LOCAL, name = "my-app") }
        c.submitNewProject()
        assertEquals(NewProjectPhase.APPROVAL, c.newProject.value!!.phase)
        c.decideNewProjectApproval(true)
        assertEquals(listOf("ap1:approve:n1"), b.decided)
        assertEquals("approved", c.newProject.value!!.approval?.status)

        // refused, and no lock at all: nothing is sent, the person is told
        val refusals: List<Pair<ApprovalGate?, CodeNotice>> = listOf(gate(false) to CodeNotice.UnlockFailed, gate(null) to CodeNotice.NoLock, null to CodeNotice.NoLock)
        for ((g, notice) in refusals) {
            val s2 = scope()
            val b2 = pending()
            val c2 = CodeController(b2, s2, gate = g)
            c2.newProjectPollMs = 0
            val seen = mutableListOf<CodeNotice>()
            s2.backgroundScope.launch { c2.notices.collect { seen += it } }
            c2.openNewProject()
            c2.editNewProject { it.copy(kind = NewProjectKind.LOCAL, name = "my-app") }
            c2.submitNewProject()
            c2.decideNewProjectApproval(true)
            assertTrue(b2.decided.isEmpty())
            assertFalse(c2.newProject.value!!.deciding)
            assertEquals(listOf(notice), seen)
        }
    }

    @Test
    fun denyNeedsNoUnlock() {
        val sc = scope()
        val card = ApprovalCard(id = "ap1", nonce = "n1", canApprove = true)
        val b = Fake().apply { postResult = { NewProjectResult(key = "k1", status = "approval_pending", approval = card) } }
        val c = CodeController(b, sc, gate = null)
        c.newProjectPollMs = 0
        c.openNewProject()
        c.editNewProject { it.copy(kind = NewProjectKind.LOCAL, name = "my-app") }
        c.submitNewProject()
        c.decideNewProjectApproval(false)
        assertEquals(listOf("ap1:deny:n1"), b.decided)
        assertEquals("denied", c.newProject.value!!.approval?.status)
    }

    @Test
    fun anUnlinkedConnectionReturnsToTheFormWithTheHint() {
        val sc = scope()
        val b = Fake().apply { postError = BrainApiException(422, "code.connection_not_linked", "not linked") }
        val c = CodeController(b, sc)
        c.openNewProject()
        c.editNewProject { it.copy(kind = NewProjectKind.LOCAL, name = "my-app") }
        c.submitNewProject()
        val np = c.newProject.value!!
        assertEquals(NewProjectPhase.FORM, np.phase)
        assertTrue(np.connectionNotLinked)
        // any other refusal is an error the person can retry
        b.postError = BrainApiException(500, "x", "boom")
        c.submitNewProject()
        assertEquals(NewProjectPhase.ERROR, c.newProject.value!!.phase)
        assertEquals("boom", c.newProject.value!!.error)
    }

    @Test
    fun closingTheCreationReadsTheFoldersAgain() {
        val sc = scope()
        val b = Fake()
        val c = CodeController(b, sc)
        c.openNew()
        c.openNewProject()
        b.catalogResult = CodeCatalog(projects = listOf(io.github.enricof64.eri.shared.history.CodeProject(path = "/p/my-app", git = true)))
        c.closeNewProject()
        assertNull(c.newProject.value)
        assertEquals(listOf("/p/my-app"), c.newSession.value!!.projects.map { it.path })
    }
}
