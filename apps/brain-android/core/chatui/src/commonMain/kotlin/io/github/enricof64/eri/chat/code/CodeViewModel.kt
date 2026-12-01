// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CodeAdvisor
import io.github.enricof64.eri.shared.history.CodeModelChangeRequest
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.history.CodeCli
import io.github.enricof64.eri.shared.history.CodeCatalogAll
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodePushTarget
import io.github.enricof64.eri.shared.history.CodeCheckResult
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeFinishRequest
import io.github.enricof64.eri.shared.history.CodeFinishResult
import io.github.enricof64.eri.shared.history.CodeForkCleanup
import io.github.enricof64.eri.shared.history.CodeForkList
import io.github.enricof64.eri.shared.history.CodeModeResult
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodePlan
import io.github.enricof64.eri.shared.history.CodePlanDocs
import io.github.enricof64.eri.shared.history.CodePlanResponse
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.CodeProjectList
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeSpaceProject
import io.github.enricof64.eri.shared.history.CodeUnifiedProject
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.history.NewProjectRequest
import io.github.enricof64.eri.shared.history.NewProjectResult
import io.github.enricof64.eri.shared.history.NewProjectForm
import io.github.enricof64.eri.shared.history.NewProjectFormLogic
import io.github.enricof64.eri.shared.history.NewProjectPhase
import io.github.enricof64.eri.shared.history.NewProjectSpace
import io.github.enricof64.eri.shared.history.NewProjectUi
import io.github.enricof64.eri.shared.net.NewProjectRunner
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** What the Code screens need from the server (SPEC §25); a fake in tests. */
interface CodeSource {
    suspend fun sessions(): List<CodeSession>
    suspend fun session(id: String): CodeSession
    /** SPEC §495: the events of a mirrored `eri` CLI session after [after] (read only). */
    suspend fun cliEvents(id: String, after: Int, limit: Int): io.github.enricof64.eri.shared.history.CodeCliEvents =
        io.github.enricof64.eri.shared.history.CodeCliEvents()
    /** SPEC §495: deletes a mirrored `eri` CLI session on the server. */
    suspend fun deleteCli(id: String) { throw UnsupportedOperationException() }
    /** SPEC §771: driving a QuERI session. An older server (or a fake) offers nothing: `enabled = false`. */
    suspend fun remoteConfig(): io.github.enricof64.eri.shared.history.RemoteConfig = io.github.enricof64.eri.shared.history.RemoteConfig()
    suspend fun remoteMachines(): List<io.github.enricof64.eri.shared.history.RemoteMachine> = emptyList()
    suspend fun remoteRequests(machineId: String): List<io.github.enricof64.eri.shared.history.RemoteRequest> = emptyList()
    suspend fun remoteMessage(machineId: String, body: JsonObject): io.github.enricof64.eri.shared.history.RemoteSent = throw UnsupportedOperationException()
    suspend fun remoteRevoke(machineId: String) { throw UnsupportedOperationException() }
    /** The live stream of a mirrored session (events, state, requests, acks); ends when the server closes it. */
    fun cliStream(id: String, after: Int): Flow<io.github.enricof64.eri.shared.history.RemoteFrame?> = kotlinx.coroutines.flow.emptyFlow()
    /** SPEC §779: the session board (default: the server has none). */
    suspend fun board(id: String): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardOps(id: String, rev: Int, ops: kotlinx.serialization.json.JsonArray): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardPreview(id: String, card: String, to: String): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardExport(id: String, target: String, preview: Boolean, confirmed: Boolean): JsonObject = throw UnsupportedOperationException("board")
    suspend fun projects(): CodeProjectList
    /** The picker (SPEC §28.1): projects with forge badges + connections; default = the plain folders. */
    suspend fun catalog(): CodeCatalog = CodeCatalog(projects = projects().results)
    /** The unified catalog (SPEC §28.2): personal space only, ERI Code owner only; default = null (older server). */
    suspend fun catalogAll(): CodeCatalogAll? = null
    /** SPEC §147: how ERI Code opens a project («Manda a ERI Code»); null = none / older server. */
    suspend fun checkout(projectId: String): io.github.enricof64.eri.shared.history.CodeCheckout? = null
    suspend fun models(): CodeModelList
    suspend fun capabilities(): CodeCapabilities
    suspend fun create(body: CodeCreateRequest): CodeSession
    suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot
    fun events(id: String, after: Int): Flow<JsonObject?>
    suspend fun message(id: String, text: String, delivery: String, attachments: List<String> = emptyList())
    /** SPEC §25.18: store a phone file in the session's workspace (`.uploads/`). */
    suspend fun uploadFile(id: String, name: String, bytes: ByteArray): JsonObject
    /** SPEC §25.18: the bytes of an uploaded file (the images in the chat). */
    suspend fun fileBytes(id: String, name: String): ByteArray
    /** SPEC §137: a file the agent shared, streamed into [sink]; the bytes written. */
    suspend fun downloadShared(id: String, fileId: String, sink: suspend (ByteArray, Int) -> Unit): Long =
        throw UnsupportedOperationException()
    /** SPEC §147: one folder of the session's workspace, read-only. */
    suspend fun files(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String):
        io.github.enricof64.eri.shared.history.CodeFileList = throw UnsupportedOperationException()
    suspend fun filePreview(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String): ByteArray =
        throw UnsupportedOperationException()
    suspend fun downloadFile(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String,
                             sink: suspend (ByteArray, Int) -> Unit): Long = throw UnsupportedOperationException()
    suspend fun resume(id: String)
    suspend fun abort(id: String)
    /** «Compatta ora»: the agent condenses its context (the result arrives on the event stream). */
    suspend fun compact(id: String)
    /**
     * `!<command>` (SPEC §27.10): the owner's bypass — brain-assist's already-deployed
     * `POST .../direct-exec`, same execution path as `host_exec`, minus the phone-approval
     * wait. The answer is `{output}` or `{error}` (hostops' own shape), never a chat turn.
     */
    suspend fun directExec(id: String, command: String): JsonObject = throw UnsupportedOperationException()
    suspend fun diff(id: String): CodeDiff
    suspend fun check(id: String): CodeCheckResult
    suspend fun finish(id: String, body: CodeFinishRequest): CodeFinishResult
    suspend fun delete(id: String)
    suspend fun approval(approvalId: String): ApprovalRequest
    suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean = false)
    suspend fun merge(sessionId: String): JsonObject = throw UnsupportedOperationException()
    suspend fun extend(sessionId: String): JsonObject = throw UnsupportedOperationException()
    /** The plan and its documents (SPEC §25.16). */
    suspend fun plan(id: String): CodePlanResponse
    /** `approve` | `revise` | `reject`; the server's answer (`plan`, `started`). */
    suspend fun reviewPlan(id: String, action: String, feedback: String): JsonObject
    /**
     * Ticket #42: the unified code mode, at any time from the composer chip (the one switch).
     * `full_auto` answers `{status: "approval_pending", approval_id}` instead of switching at once.
     */
    suspend fun setCodeMode(id: String, codeMode: String, planTasks: Boolean?, openspecInit: Boolean?, confirmed: Boolean?): CodeModeResult
    /** Work sessions (SPEC §55.3): `project` | `private`; its author or a space owner/admin. */
    suspend fun setVisibility(id: String, visibility: String): CodeSession = throw UnsupportedOperationException()
    /** SPEC §125: `POST /v1/code/sessions/{id}/model`, between prompts. */
    suspend fun setModel(id: String, body: CodeModelChangeRequest): CodeSession = throw UnsupportedOperationException()
    /** SPEC §193: `POST /v1/code/sessions/{id}/advisor`. */
    suspend fun setAdvisor(id: String, enabled: Boolean, model: String?): CodeAdvisor = throw UnsupportedOperationException()
    /** Request or revoke server access (SPEC §27.9). */
    suspend fun hostAccess(id: String, enable: Boolean, reason: String = ""): JsonObject = throw UnsupportedOperationException()
    /** «Revoca internet» (SPEC §138.2). */
    suspend fun revokeNet(id: String): JsonObject = throw UnsupportedOperationException()
    /** SPEC §86: the local forks of a main project folder. */
    suspend fun forks(project: String, fresh: Boolean = false): CodeForkList = CodeForkList()
    /** SPEC §86: remove the merged, clean forks ([paths] empty = all of them). */
    suspend fun cleanForks(project: String, paths: List<String>): CodeForkCleanup = CodeForkCleanup()
    /** SPEC §112: create a new project (scratch, fork, or local). */
    suspend fun newProject(body: NewProjectRequest): NewProjectResult = throw UnsupportedOperationException()
    /** SPEC §112: where a creation stands. */
    suspend fun newProjectStatus(key: String): NewProjectResult = throw UnsupportedOperationException()
    /** SPEC §112: the forge connections (personal, or of work space [spaceId]). */
    suspend fun connections(spaceId: String?): List<CodeForgeConnection> = emptyList()
    /** «Approva» / «Nega» on an approval card (`/v1/app/approvals/{id}`). */
    suspend fun decideApproval(approvalId: String, decision: String, nonce: String) { throw UnsupportedOperationException() }
    /** SPEC §126: the personal context's default space for «Nuovo progetto»; null = older server (personal). */
    suspend fun projectsSpace(): NewProjectSpace? = null
    /** SPEC §126: the person's spaces (personal + work), for the «Dove» picker; empty = no picker. */
    suspend fun spaces(): List<NewProjectSpace> = emptyList()
    /** `web_base` of `GET /v1/integrations`: turns a dashboard path into an https link; null = none. */
    suspend fun webBase(): String? = null
}

/** The real one: the API of the ACTIVE profile. */
class ApiCodeSource(
    private val repository: BrainRepository,
    private val sections: suspend () -> SectionsApi? = { null },
) : CodeSource {
    private suspend fun api() = repository.code()
    override suspend fun sessions() = api().sessions(includeCli = true).results
    override suspend fun cliEvents(id: String, after: Int, limit: Int) = api().cliEvents(id, after, limit)
    override suspend fun deleteCli(id: String) { api().deleteCli(id) }
    override suspend fun remoteConfig() = api().remoteConfig()
    override suspend fun remoteMachines() = api().remoteMachines()
    override suspend fun remoteRequests(machineId: String) = api().remoteRequests(machineId)
    override suspend fun remoteMessage(machineId: String, body: JsonObject) = api().remoteMessage(machineId, body)
    override suspend fun remoteRevoke(machineId: String) { api().remoteRevoke(machineId) }
    override fun cliStream(id: String, after: Int): Flow<io.github.enricof64.eri.shared.history.RemoteFrame?> =
        flow { emitAll(api().cliStream(id, after)) }
    override suspend fun session(id: String) = api().session(id)
    override suspend fun projects() = api().projects()
    override suspend fun catalog() = api().catalog()
    override suspend fun catalogAll() = api().catalogAll()
    override suspend fun checkout(projectId: String) = api().checkout(projectId)
    override suspend fun models() = api().models()
    override suspend fun capabilities() = api().capabilities()
    override suspend fun create(body: CodeCreateRequest) = api().create(body)
    override suspend fun snapshot(id: String, after: Int) = api().eventsSnapshot(id, after)
    override fun events(id: String, after: Int): Flow<JsonObject?> = flow { emitAll(api().events(id, after)) }
    override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) {
        api().message(id, text, delivery, attachments)
    }

    override suspend fun uploadFile(id: String, name: String, bytes: ByteArray): JsonObject =
        api().uploadFile(id, name, bytes)

    override suspend fun fileBytes(id: String, name: String): ByteArray = api().fileBytes(id, name)
    override suspend fun downloadShared(id: String, fileId: String, sink: suspend (ByteArray, Int) -> Unit): Long =
        api().downloadShared(id, fileId, sink)
    override suspend fun files(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = api().files(src, path)
    override suspend fun filePreview(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = api().filePreview(src, path)
    override suspend fun downloadFile(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String,
                                      sink: suspend (ByteArray, Int) -> Unit) = api().downloadFile(src, path, sink)
    override suspend fun resume(id: String) { api().resume(id) }
    override suspend fun abort(id: String) { api().abort(id) }
    override suspend fun compact(id: String) { api().compact(id) }
    override suspend fun directExec(id: String, command: String): JsonObject = api().directExec(id, command)
    override suspend fun diff(id: String) = api().diff(id)
    override suspend fun check(id: String) = api().check(id)
    override suspend fun finish(id: String, body: CodeFinishRequest) = api().finish(id, body)
    override suspend fun delete(id: String) = api().delete(id)
    override suspend fun approval(approvalId: String) = api().approval(approvalId)
    override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) { api().decide(id, key, decision, nonce, remember) }
    override suspend fun merge(sessionId: String) = api().merge(sessionId)
    override suspend fun extend(sessionId: String) = api().extend(sessionId)
    override suspend fun plan(id: String) = api().plan(id)
    override suspend fun board(id: String) = api().board(id)
    override suspend fun boardOps(id: String, rev: Int, ops: kotlinx.serialization.json.JsonArray) = api().boardOps(id, rev, ops)
    override suspend fun boardPreview(id: String, card: String, to: String) = api().boardPreview(id, card, to)
    override suspend fun boardExport(id: String, target: String, preview: Boolean, confirmed: Boolean) = api().boardExport(id, target, preview, confirmed)
    override suspend fun reviewPlan(id: String, action: String, feedback: String) = api().reviewPlan(id, action, feedback)
    override suspend fun setCodeMode(id: String, codeMode: String, planTasks: Boolean?, openspecInit: Boolean?, confirmed: Boolean?) =
        api().setCodeMode(id, codeMode, planTasks, openspecInit, confirmed)
    override suspend fun setVisibility(id: String, visibility: String) = repository.spacesApi().setSessionVisibility(id, visibility)
    override suspend fun setModel(id: String, body: CodeModelChangeRequest) = api().setModel(id, body)
    override suspend fun setAdvisor(id: String, enabled: Boolean, model: String?) = api().setAdvisor(id, enabled, model)
    override suspend fun hostAccess(id: String, enable: Boolean, reason: String) = api().hostAccess(id, enable, reason)
    override suspend fun revokeNet(id: String) = api().revokeNet(id)
    override suspend fun forks(project: String, fresh: Boolean) = api().forks(project, fresh)
    override suspend fun cleanForks(project: String, paths: List<String>) = api().cleanForks(project, paths)
    override suspend fun newProject(body: NewProjectRequest) = api().newProject(body)
    override suspend fun newProjectStatus(key: String) = api().newProjectStatus(key)
    override suspend fun connections(spaceId: String?) = api().connections(spaceId)
    override suspend fun decideApproval(approvalId: String, decision: String, nonce: String) {
        api().decideApproval(approvalId, decision, nonce)
    }
    override suspend fun projectsSpace() = api().projectsSpace()
    override suspend fun spaces(): List<NewProjectSpace> =
        repository.spacesApi().list().spaces.map { NewProjectSpace(id = it.id, kind = it.kind, name = it.name) }
    override suspend fun webBase(): String? = sections()?.integrations()?.webBase
}

enum class CodePage { HOME, NEW, SESSION }

/** Whether this profile may use Code: the server says (403 `code.forbidden`, 503 `code.not_configured`). */
enum class CodeAccess { UNKNOWN, OK, FORBIDDEN, NOT_CONFIGURED }

enum class CodeTab { ACTIVITY, PLAN, CHANGES, FILES, BOARD }

object CodeSessionSource {
    const val WORKTREE = "worktree"
    const val NEW = "new"
    const val DIRECT = "direct"
    /** A fresh clone from GitHub/Forgejo, then a worktree on it (SPEC §28). */
    const val CLONE = "clone"
}

/**
 * Where the session's code comes from (SPEC §28.5, «Claude Code style»): the
 * project is picked first, then its source, then the session opens EMPTY and
 * ready — the first message is written inside it.
 */
object CodeSourceKind {
    /** The local repository as it is (a branch off its HEAD), or the plain folder. */
    const val LOCAL = "local"
    /** The local repository, directly in its folder (no branch; phone approval). */
    const val DIRECT = "direct"
    /** The local repository refreshed from GitHub/Forgejo (`fetch`), branching off origin's default branch. */
    const val REMOTE = "remote"
    /** A repository cloned from a forge connection. */
    const val CLONE = "clone"
    /** An empty new project. */
    const val NEW = "new"
}

/** The two steps of «Nuova sessione»: pick a project, then its source (and, folded, the settings). */
enum class NewSessionStep { PROJECT, SOURCE }

private val OWNER_RE = Regex("^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")

/** SPEC §86: the forks of one main project in the picker, opened with its «N fork attivi» chip. */
data class ForkPanel(
    val open: Boolean = false,
    val loading: Boolean = false,
    val data: CodeForkList? = null,
    val error: String? = null,
    val busy: Boolean = false,
)

data class NewSessionForm(
    val projects: List<CodeProject> = emptyList(),
    val models: List<CodeModelInfo> = emptyList(),
    val loading: Boolean = true,
    val error: String? = null,
    val mode: String = CodeSessionSource.WORKTREE,
    val project: String? = null,
    val slug: String = "",
    val executor: String? = null,
    /** null = no separate planning phase. */
    val planner: String? = null,
    /** SPEC §125: the executor's reasoning option (null = a model without options). */
    val reasoning: String? = null,
    val plannerReasoning: String? = null,
    val task: String = "",
    val check: String = "",
    val creating: Boolean = false,
    /** Unified execution mode: `classic` | `plan` | `semi_auto` | `full_auto` (SPEC §25). */
    val codeMode: String = CodeMode.CLASSIC,
    /** Plan mode: run tasks one by one (plan_tasks). */
    val planTasks: Boolean = false,
    /** «Inizializza OpenSpec nel progetto» is ticked. */
    val openspecConsent: Boolean = false,
    /** Semi-auto/Full-auto: the confirm dialog is open (create was asked once). */
    val confirmAuto: Boolean = false,
    /** Forge connections to clone from (catalog, SPEC §28.1). */
    val connections: List<CodeForgeConnection> = emptyList(),
    val step: NewSessionStep = NewSessionStep.PROJECT,
    /** [CodeSourceKind] of the session. */
    val source: String = CodeSourceKind.LOCAL,
    /** [CodeSourceKind.REMOTE]: the forge connection of the remote to refresh from. */
    val remoteConnection: String? = null,
    /** [CodeSourceKind.CLONE]: connection and repository. */
    val cloneConnection: String? = null,
    val cloneOwner: String = "",
    val cloneRepo: String = "",
    /** The folded «Impostazioni» (mode, models, check) is open. */
    val showSettings: Boolean = false,
    // SPEC §55.2: a work space's catalog — its code projects, the one picked for a clone, private or shared
    val spaceProjects: List<CodeSpaceProject> = emptyList(),
    val workProject: String? = null,
    val private: Boolean = false,
    /** SPEC §86: main project folder -> its fork list. */
    val forks: Map<String, ForkPanel> = emptyMap(),
    /** Unified catalog (SPEC §28.2): work projects and unlinked folders from catalogAll(); only personal space. */
    val unified: List<CodeUnifiedProject> = emptyList(),
    /** SPEC §147: «Manda a ERI Code» — the artifact sent to the session (read_artifact may read it). */
    val artifactId: String? = null,
    val artifactTitle: String = "",
    /** SPEC §147: the first message, put in the session's composer once it opens (never sent by itself). */
    val firstDraft: String = "",
    /** The chat had no project (or its folder is not here): the person picks it. */
    val pickProject: Boolean = false,
) {
    /** The catalog is a work space's: sessions belong to a project, `direct`/`new` are refused. */
    val work: Boolean get() = spaceProjects.isNotEmpty() || projects.any { it.projectId != null }
    /** Work projects that have no local folder and can be cloned through a connection of the space. */
    val clonable: List<CodeSpaceProject> get() = spaceProjects.filter { it.clone && !it.local }
    /** The forge remotes of the selected local repository (GitHub / Forgejo). */
    val remoteTargets: List<CodePushTarget> get() = selectedProject?.takeIf { it.git }?.pushTargets
        ?.distinctBy { it.connectionId }.orEmpty()
    val remoteTarget: CodePushTarget? get() = remoteTargets.firstOrNull { it.connectionId == remoteConnection }
    private val cloneValid: Boolean get() = cloneConnection != null && connections.any { it.id == cloneConnection } &&
        OWNER_RE.matches(cloneOwner.trim()) && OWNER_RE.matches(cloneRepo.trim().removeSuffix(".git"))
    val selectedProject: CodeProject? get() = projects.firstOrNull { it.path == project }
    /** Local models first, paid API models after them (badged in the picker). */
    /** SPEC §125: base rows only (a thinking variant is folded into its base and its reasoning selector). */
    val executors: List<CodeModelInfo> get() = CodeModelChoice.forRole(models, "executor")
    val planners: List<CodeModelInfo> get() = CodeModelChoice.forRole(models, "planner")
    /** The reasoning selector of the executor / the planner (empty = none shown). */
    val reasoningOptions: List<String> get() = CodeModelChoice.options(models, executor)
    val plannerReasoningOptions: List<String> get() = if (planner == null) emptyList() else CodeModelChoice.options(models, planner)

    /** A model picked in the list: its reasoning starts from the model's own start option. */
    fun withExecutor(id: String): NewSessionForm = CodeModelChoice.resolve(models, id).let { copy(executor = it.model, reasoning = it.reasoning) }
    fun withPlanner(id: String?): NewSessionForm =
        if (id == null) copy(planner = null, plannerReasoning = null)
        else CodeModelChoice.resolve(models, id).let { copy(planner = it.model, plannerReasoning = it.reasoning) }
    /** A worktree needs a git repository. */
    val modeAllowed: Boolean get() = mode != CodeSessionSource.WORKTREE || selectedProject?.git != false
    /** Plan mode needs a git workspace: not available «directly in the folder». */
    fun codeModeAllowed(m: String): Boolean = !(m == CodeMode.PLAN && mode == CodeSessionSource.DIRECT)
    /** Plan on a project without OpenSpec (or a new one): the consent checkbox must be ticked. */
    val needsOpenspecConsent: Boolean get() = codeMode == CodeMode.PLAN &&
        (mode == CodeSessionSource.NEW || mode == CodeSessionSource.CLONE || selectedProject?.openspec != true)
    /** The project already uses OpenSpec: «Il progetto usa OpenSpec: N specifiche». */
    val projectOpenspecSpecs: Int? get() = selectedProject?.takeIf { it.openspec && mode != CodeSessionSource.NEW && mode != CodeSessionSource.CLONE }?.openspecSpecs
    /** No task needed: the session opens empty and the first message is written in it (SPEC §28.5). */
    val canCreate: Boolean get() = !creating && codeModeAllowed(codeMode) &&
        (!needsOpenspecConsent || openspecConsent) && when (mode) {
            CodeSessionSource.NEW -> CodeText.validSlug(slug)
            CodeSessionSource.CLONE -> cloneValid
            else -> project != null && modeAllowed && (source != CodeSourceKind.REMOTE || remoteTarget != null)
        }

    /** A Plan choice that the workspace mode no longer allows falls back to Classic. */
    fun normalized(): NewSessionForm = if (codeModeAllowed(codeMode)) this else copy(codeMode = CodeMode.CLASSIC)

    /** The body of `POST /v1/code/sessions`; [autoConfirmed] only after the Auto confirm step. */
    fun request(autoConfirmed: Boolean = false): CodeCreateRequest = CodeCreateRequest(
        mode = mode, task = task.trim(),
        path = if (mode == CodeSessionSource.NEW || mode == CodeSessionSource.CLONE) null else project,
        slug = if (mode == CodeSessionSource.NEW) slug else null,
        connectionId = when {
            mode == CodeSessionSource.CLONE -> cloneConnection
            source == CodeSourceKind.REMOTE && mode == CodeSessionSource.WORKTREE -> remoteTarget?.connectionId
            else -> null
        },
        repoOwner = if (mode == CodeSessionSource.CLONE) cloneOwner.trim() else null,
        repoName = if (mode == CodeSessionSource.CLONE) cloneRepo.trim().removeSuffix(".git") else null,
        fetch = if (source == CodeSourceKind.REMOTE && mode == CodeSessionSource.WORKTREE) true else null,
        model = executor, plannerModel = planner,
        reasoning = CodeModelChoice.reasoningFor(models, executor, reasoning),
        plannerReasoning = planner?.let { CodeModelChoice.reasoningFor(models, it, plannerReasoning) },
        check = check.trim().ifBlank { null },
        // New unified execution mode (SPEC §25)
        codeMode = codeMode,
        planTasks = if (codeMode == CodeMode.PLAN) planTasks else null,
        openspecInit = if (needsOpenspecConsent && openspecConsent) true else null,
        autoConfirmed = if (codeMode in CodeMode.AUTO && autoConfirmed) true else null,
        projectId = if (!work) null else if (mode == CodeSessionSource.CLONE) workProject else selectedProject?.projectId,
        artifactId = ArtifactToCode.validId(artifactId),
        visibility = if (!work) null else if (private) "private" else "project",
    )
    /** Paid models chosen: the note to show (cost is billed by the provider). */
    val costNotes: List<String> get() = listOfNotNull(executor, planner).mapNotNull { id ->
        models.firstOrNull { it.id == id && it.paid }?.let { m -> m.costNote ?: "" }
    }
}

data class DiffState(
    val loading: Boolean = true,
    val files: List<DiffFile> = emptyList(),
    val truncated: Boolean = false,
    val error: String? = null,
)

/** The «Piano» tab: the change's documents from `GET …/plan`. */
data class PlanDocsState(
    val loading: Boolean = true,
    val docs: CodePlanDocs? = null,
    val error: String? = null,
)

/** A file chosen in the composer, not sent yet (SPEC §25.18). */
data class PendingFile(
    val name: String,
    val bytes: ByteArray,
    val image: Boolean,
    /** Where it was picked (`content://…`), for the composer's thumbnail; null = unknown. */
    val uri: String? = null,
)

data class OpenSession(
    val session: CodeSession,
    val live: CodeLive = CodeLive(),
    val loading: Boolean = true,
    /** The session or its history did not load (error or [CodeViewModel.OPEN_TIMEOUT_MS]): «Riprova», never a spinner forever. */
    val loadFailed: Boolean = false,
    val connected: Boolean = false,
    val tab: CodeTab = CodeTab.ACTIVITY,
    val diff: DiffState? = null,
    /** key (runner request id, `start`, `pr`) → what to show. */
    val approvals: Map<String, CodeApprovalUi> = emptyMap(),
    val capabilities: CodeCapabilities? = null,
    /** The action in flight (`message`, `abort`, `keep`, …), to disable the buttons. */
    val busy: String? = null,
    val checking: Boolean = false,
    /** A draft PR / new repository is waiting for the phone. */
    val prPending: Boolean = false,
    /** Which one: `pr` or `publish` (the key in the session's `approvals`). */
    val pendingFinishKey: String = CodeApprovals.PR,
    /** A switch to Full-auto waits for its approval: its card shows on this screen at once (key [CodeApprovals.FULL_AUTO]). */
    val modePending: Boolean = false,
    /** Server access waits for its approval: its card shows here at once (key [CodeApprovals.HOST_ACCESS]). */
    val hostPending: Boolean = false,
    val planDocs: PlanDocsState? = null,
    /** «Cambia modalità» to this mode needs the OpenSpec consent (422 `code.openspec_consent`). */
    val modeConsent: String? = null,
    /** SPEC §125: the Code models (`GET /v1/code/models`), for the composer's model chip; empty = no chip. */
    val models: List<CodeModelInfo> = emptyList(),
    /** SPEC §125: a switch to this paid model waits for the paid confirmation. */
    val paidSwitch: CodeModelInfo? = null,
    /** SPEC §193: turning the advisor on with this paid model waits for the paid confirmation. */
    val paidAdvisor: CodeModelInfo? = null,
    /**
     * `!<command>` (SPEC §27.10): the server's answer to show the owner — never a chat
     * turn (it never touches [live]'s turns), a dialog instead (a toast truncates and
     * auto-dismisses long before anyone reads `[exit N] … stdout: …`). Null = none pending.
     */
    val directExecOutput: String? = null,
) {
    /** SPEC §125: the executor now (base row + reasoning). */
    val currentModel: CodeModelPick get() = CodeModelChoice.current(session, models)
    /** The model chip is offered and usable now (between prompts). */
    val canChangeModel: Boolean get() = CodeModelChoice.canChange(loading, loadFailed, busy, active, closed, status)

    /** The unified code mode now (SPEC §25); the live mode event wins. */
    val codeMode: String get() = CodeMode.of(live.codeMode, session.codeMode, session.sessionMode, session.permissionMode)
    /** The modes this session may switch to. */
    val codeModes: List<String> get() = session.codeModes.filter { it in CodeMode.ALL }.ifEmpty { CodeMode.ALL }
    /** The live plan (a `plan` event) wins over the session's. */
    val plan: CodePlan? get() = live.plan?.let { CodePlans.merge(session.plan, it) } ?: session.plan
    /** The «Bacheca» tab (SPEC §779) is shown: the server has the session board on (a compact `board` line in the session). */
    val hasBoard: Boolean get() = session.board?.enabled == true
    /** The «Piano» tab is shown: Plan/Task mode, or a plan exists. */
    val hasPlan: Boolean get() = codeMode == CodeMode.PLAN || plan?.state != null
    /** Mode targets: only strictly stricter modes, and not on a closed session. */
    val canReview: Boolean get() = busy == null && codeMode == CodeMode.PLAN && plan?.state == CodePlans.PROPOSED
    val autoView: CodeAutoView? get() =
        CodeAutoView.of(codeMode, session, live)
    /** The tabs of a phone-sized screen, in order. */
    val tabs: List<CodeTab> get() = (if (hasPlan) listOf(CodeTab.ACTIVITY, CodeTab.PLAN, CodeTab.CHANGES, CodeTab.FILES)
        else listOf(CodeTab.ACTIVITY, CodeTab.CHANGES, CodeTab.FILES)) + (if (hasBoard) listOf(CodeTab.BOARD) else emptyList())

    /** brain-assist's status wins where the runner knows nothing (start approval, denied, closed). */
    val status: String get() = when {
        session.status in SERVER_ONLY -> session.status
        live.finished != null -> live.status
        live.status.isNotBlank() -> live.status
        else -> session.status
    }
    val active: Boolean get() = CodeStatus.isActive(status) || (live.running && !CodeStatus.isClosed(status))
    val closed: Boolean get() = CodeStatus.isClosed(status)
    /** The keys that wait for a phone answer, in the order they appeared. */
    val pendingKeys: List<String> get() = buildList {
        if (status == CodeStatus.PENDING_APPROVAL) add(CodeApprovals.START)
        live.pending.forEach { add(it.requestId) }
        if (prPending) add(pendingFinishKey)
        if (modePending && codeMode != CodeMode.FULL_AUTO) add(CodeApprovals.FULL_AUTO)
        if (hostPending && session.hostAccess?.state != "on" && session.hostAccess?.state != "always") add(CodeApprovals.HOST_ACCESS)
    }
    /** The ring: the live value wins over the session's (persisted) one; null = not shown. */
    val contextUsage: io.github.enricof64.eri.shared.history.CodeContextUsage? get() = live.contextUsage ?: session.contextUsage
    val compacting: Boolean get() = live.compacting || busy == "compact"
    /** «Compatta ora»: an idle, open session whose agent already has a context. */
    val canCompact: Boolean get() = contextUsage != null && busy == null && !active && !closed && !compacting &&
        status != CodeStatus.PENDING_APPROVAL && session.status != CodeStatus.ERROR
    val canFinish: Boolean get() = !active && !closed && status != CodeStatus.PENDING_APPROVAL && session.status != CodeStatus.ERROR
    /** Where a draft PR (`pr`) or a new repository (`publish`) can go. */
    fun targets(action: String) = capabilities?.targets(action).orEmpty()
    /** The forge action of this session's mode: `pr` (branch) or `publish` (new project); null = none. */
    val forgeAction: String? get() = when (session.mode) {
        CodeSessionSource.WORKTREE -> CodeApprovals.PR
        CodeSessionSource.NEW -> CodeApprovals.PUBLISH
        else -> null
    }

    companion object {
        private val SERVER_ONLY = setOf(CodeStatus.PENDING_APPROVAL, CodeStatus.DENIED, CodeStatus.FINISHED, CodeStatus.DISCARDED)
    }
}

data class CodeUiState(
    val page: CodePage = CodePage.HOME,
    val access: CodeAccess = CodeAccess.UNKNOWN,
    val sessions: List<CodeSession> = emptyList(),
    val loading: Boolean = false,
    val error: String? = null,
    val form: NewSessionForm? = null,
    val newProject: NewProjectUi? = null,
    val open: OpenSession? = null,
    /** SPEC §495: a mirrored terminal session of the `eri` CLI, open read only. */
    val cli: io.github.enricof64.eri.chatui.code.CliView? = null,
    /** SPEC §771: the machines that can be driven from here (empty: remote control is off or none is known). */
    val machines: List<io.github.enricof64.eri.shared.history.RemoteMachine> = emptyList(),
    /** The «Macchine» page is open. */
    val machinesOpen: Boolean = false,
)

sealed interface CodeNotice {
    data class Error(val text: String) : CodeNotice
    data object Kept : CodeNotice
    data object Discarded : CodeNotice
    data object PrRequested : CodeNotice
    data object Approved : CodeNotice
    /** SPEC §97: a limit is close ([minutes] of time or [calls] LLM calls left). */
    data class BudgetWarning(val minutes: Int? = null, val calls: Int? = null) : CodeNotice
    /** SPEC §97: «Mergia» sent, the approval waits on the phone. */
    data object MergeRequested : CodeNotice
    data object Denied : CodeNotice
    data object NotFound : CodeNotice
    /** The session did not load in [CodeViewModel.OPEN_TIMEOUT_MS] (the runner is not answering). */
    data object LoadTimeout : CodeNotice
    data class ModeChanged(val mode: String) : CodeNotice
    /** Ticket #42: switching into Full-auto (create or a mode switch) waits for a phone approval. */
    data object FullAutoApprovalPending : CodeNotice
    /** Ticket #42: Full-auto was asked but the server refused it (`full_auto.status == "unavailable"`). */
    data class FullAutoUnavailable(val reason: String) : CodeNotice
    /** Ticket #42: a `risky_action` event — a destructive server command ran without a tap (Full-auto). */
    data class RiskyAction(val what: String) : CodeNotice
    data object PlanApproved : CodeNotice
    data object PlanRevising : CodeNotice
    data object PlanRejected : CodeNotice
    /** «Compatta ora» refused (409): `session.busy` | `compact.empty` | another code. */
    data class CompactRefused(val code: String) : CodeNotice
    /** Server access request sent to the phone for approval. */
    data object HostAccessRequested : CodeNotice
    /** SPEC §86: what «Pulisci» did. */
    data class ForksCleaned(val removed: Int, val skipped: Int, val errors: Int) : CodeNotice
    /**
     * SPEC §27.10: the composer's leading `!` was refused — a work-space session
     * (the client-side courtesy; see [CodeChat.directExecAllowed]). The textarea
     * is NOT cleared for this one, unlike every other accepted send, so the owner
     * can see and fix what they typed.
     */
    data object DirectExecSpace : CodeNotice
    /**
     * SPEC §27.10: a `!` command was accepted and is running now — a `docker
     * compose pull` or similar can take well over a minute, and unlike every
     * other action the composer clears AT ONCE (same as the web dashboard):
     * with no feedback at all until [OpenSession.directExecOutput] eventually
     * lands, a slow command looks exactly like a silently failed bypass.
     */
    data object DirectExecRunning : CodeNotice
}

/**
 * The «Code» section of the chat app (SPEC §25): sessions, a new session, one
 * session live (events over SSE from the last seq, reconnecting), diff, check,
 * finish, and the phone approvals. Leaving the screen only stops LISTENING:
 * the session goes on on the server, and its end is notified.
 */
class CodeViewModel(
    private val source: CodeSource,
    private val describe: (Throwable) -> String,
    private val now: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
    /** The scope the view model runs in; null = the usual one (main dispatcher). A host that owns its scope passes it. */
    scope: kotlinx.coroutines.CoroutineScope? = null,
) : ViewModel(scope ?: io.github.enricof64.eri.chat.defaultViewModelScope()) {
    private val _state = MutableStateFlow(CodeUiState())
    val state: StateFlow<CodeUiState> = _state.asStateFlow()
    /** What the session board's pane talks to (SPEC §779): the same source as everything else on this screen. */
    val codeSource: CodeSource get() = source
    private val _notices = MutableSharedFlow<CodeNotice>(extraBufferCapacity = 8)
    val notices: SharedFlow<CodeNotice> = _notices
    private var streamJob: Job? = null
    private var pollJob: Job? = null
    private var approvalsJob: Job? = null
    private var inForeground = true

    // ── attachments (SPEC §25.18) ───────────────────────────────────────

    /** The files chosen in the composer, not sent yet: they go to the session's workspace. */
    private val _pendingFiles = MutableStateFlow<List<PendingFile>>(emptyList())
    val pendingFiles: StateFlow<List<PendingFile>> = _pendingFiles.asStateFlow()

    /** Add a file from the pickers. Ten at most (the server's per-message cap). */
    fun addPendingFile(name: String, bytes: ByteArray, image: Boolean, uri: String? = null) {
        if (bytes.isEmpty()) return
        _pendingFiles.update { list -> if (list.size >= 10) list else list + PendingFile(name, bytes, image, uri) }
    }

    fun removePendingFile(name: String) { _pendingFiles.update { list -> list.filterNot { it.name == name } } }

    fun clearPendingFiles() { _pendingFiles.value = emptyList() }

    /**
     * Read a picked file (SPEC §25.18) and add it to the pending list. [read] does the platform part
     * (the content provider: display name + capped bytes) and may throw; the Android `pickAttachment`
     * extension wraps it for a `Uri`.
     */
    fun pickAttachmentWith(uri: String, limitMessage: String, onToast: (String) -> Unit, read: suspend () -> Pair<String?, ByteArray?>) {
        // the cap first: an eleventh file is never read
        if (_pendingFiles.value.size >= 10) {
            onToast(limitMessage)
            return
        }
        viewModelScope.launch {
            val picked = try {
                read()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                onToast(describe(e))
                return@launch
            }
            val name = picked.first ?: "allegato"
            val bytes = picked.second
            if (bytes == null || bytes.isEmpty()) {
                onToast(describe(Exception("empty file")))
                return@launch
            }
            if (_pendingFiles.value.size >= 10) {
                onToast(limitMessage)
                return@launch
            }
            addPendingFile(name, bytes, isImageName(name), uri)
        }
    }

    private fun isImageName(n: String): Boolean =
        n.substringAfterLast('.', "").lowercase() in listOf("png", "jpg", "jpeg", "gif", "webp", "bmp")

    /**
     * SPEC §137: «Scarica» on a file the agent shared. [save] creates the
     * destination (Downloads on the phone) and streams into it; the outcome
     * goes to [onDone] (null = saved) — the UI says so and opens it.
     */
    fun <D : Any> downloadSharedTo(
        f: io.github.enricof64.eri.chat.conversation.SharedFile,
        save: suspend (suspend (write: (ByteArray, Int) -> Unit) -> Unit) -> D,
        onDone: (D?, String?) -> Unit,
    ) {
        viewModelScope.launch {
            val r = try {
                val dest = save { write -> source.downloadShared(f.session, f.fileId) { b, n -> write(b, n) } }
                dest to null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                null to describe(e)
            }
            onDone(r.first, r.second)
        }
    }

    // ── «File»: the session's workspace, read-only (SPEC §147) ──────────────

    /** The open session's tree for the file browser (null: no session, or an id the routes refuse). */
    fun filesSource(): io.github.enricof64.eri.shared.history.CodeFileSource? =
        _state.value.open?.session?.let { io.github.enricof64.eri.shared.history.CodeFiles.session(it.id, it.spaceId) }

    suspend fun browseFiles(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = source.files(src, path)

    suspend fun previewFile(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = source.filePreview(src, path)

    /** «Scarica» on a workspace file: [save] creates the destination and streams into it. */
    suspend fun <D : Any> downloadFileTo(
        src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String,
        save: suspend (suspend (write: (ByteArray, Int) -> Unit) -> Unit) -> D,
    ): D = save { write -> source.downloadFile(src, path) { b, n -> write(b, n) } }

    fun describeError(e: Throwable): String = describe(e)

    /** The bytes of one uploaded image (SPEC §25.18) for the bubble; null when it cannot be read (the platform downsamples it). */
    suspend fun attachmentBytes(sid: String, name: String): ByteArray? = try {
        source.fileBytes(sid, name)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        null
    }

    // ── access + home ───────────────────────────────────────────────────────

    /** Asks the server once whether this profile may use Code (hides the section otherwise). */
    fun probe() {
        if (_state.value.access != CodeAccess.UNKNOWN) return
        refresh()
    }

    fun refresh() {
        _state.update { it.copy(loading = true, error = null) }
        viewModelScope.launch {
            try {
                val list = source.sessions()
                _state.update { it.copy(sessions = list, loading = false, access = CodeAccess.OK) }
                refreshMachines()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val access = accessOf(e)
                _state.update {
                    it.copy(loading = false, access = access ?: it.access, error = if (access == null) describe(e) else null)
                }
            }
        }
    }

    // ── a terminal session of the `eri` CLI, mirrored read only (SPEC §495) ─────

    private var cliJob: kotlinx.coroutines.Job? = null
    private var cliAttached = false

    fun openCli(s: CodeSession) {
        cliJob?.cancel()
        _state.update { it.copy(cli = io.github.enricof64.eri.chatui.code.CliView(s)) }
        cliJob = viewModelScope.launch { readCli(s.id, first = true) }
        viewModelScope.launch { loadRemote(s.id) }
    }

    fun retryCli() { _state.value.cli?.session?.let(::openCli) }

    fun closeCli() {
        cliJob?.cancel()
        cliJob = null
        _state.update { it.copy(cli = null) }
        refresh()
    }

    /**
     * The viewer is on screen with the app in front. With remote control on the server's stream (SPEC §771) shows events,
     * state and approval requests as they happen; otherwise (or when the stream cannot be had) look for new events every few
     * seconds. Nothing runs when the screen is not in front.
     */
    fun attachCli() {
        cliAttached = true
        val id = _state.value.cli?.session?.id ?: return
        if (cliJob?.isActive == true) return
        cliJob = viewModelScope.launch {
            readCli(id, first = false)
            if (_state.value.cli?.remote?.view.let { it != null && it != io.github.enricof64.eri.shared.history.RemoteView.OFF }) streamCli(id)
            pollCli(id)
        }
    }

    fun detachCli() {
        cliAttached = false
        cliJob?.cancel()
        cliJob = null
    }

    // ── SPEC §771: a QuERI session driven from the phone ─────────────────────────

    /** What the machine of this session lets the phone do; off (and invisible) unless the server says so. */
    private suspend fun loadRemote(id: String) {
        val r = try {
            val conf = source.remoteConfig()
            if (!conf.enabled) null else {
                val ms = source.remoteMachines()
                val (view, m) = io.github.enricof64.eri.shared.history.CodeRemote.view(conf, ms, id, _state.value.cli?.session?.let(CodeCli::machineOf))
                val reqs = if (m != null && !m.readOnly && view == io.github.enricof64.eri.shared.history.RemoteView.READY)
                    runCatching { source.remoteRequests(m.id) }.getOrDefault(emptyList()) else emptyList()
                val now = nowMillis()
                io.github.enricof64.eri.chatui.code.CliRemote(
                    view = view, machine = m, state = io.github.enricof64.eri.shared.history.CodeRemote.stateOf(m?.state), mode = m?.mode.orEmpty(),
                    requests = reqs.filter { it.status == "open" }.map { io.github.enricof64.eri.chatui.code.CliRequest(it, now) },
                )
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            null
        }
        _state.update { st -> st.cli?.takeIf { it.session.id == id }?.let { st.copy(cli = it.copy(remote = r ?: io.github.enricof64.eri.chatui.code.CliRemote())) } ?: st }
        // the stream starts once we know there is something to stream (the screen may already be in front)
        if (r != null && r.view != io.github.enricof64.eri.shared.history.RemoteView.OFF && cliAttached && cliJob?.isActive == true) {
            cliJob?.cancel()
            cliJob = viewModelScope.launch { streamCli(id); pollCli(id) }
        }
    }

    private fun nowMillis(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

    /** The stream from the last seq seen; reconnects when the server closes it; gives up (the poll takes over) after repeated failures. */
    private suspend fun streamCli(id: String) {
        var failures = 0
        while (currentCoroutineContext().isActive && failures < CLI_STREAM_FAILURES) {
            val after = _state.value.cli?.takeIf { it.session.id == id }?.events?.let(CodeCli::cursor) ?: return
            try {
                source.cliStream(id, after).collect { fr ->
                    failures = 0
                    if (fr != null) applyFrame(id, fr)
                }
                delay(500)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (e is BrainApiException && (e.status == 404 || e.status == 403)) return
                failures++
                delay(2_000L * failures)
            }
        }
    }

    private fun applyFrame(id: String, fr: io.github.enricof64.eri.shared.history.RemoteFrame) {
        _state.update { st ->
            val v = st.cli?.takeIf { it.session.id == id } ?: return@update st
            if (fr is io.github.enricof64.eri.shared.history.RemoteFrame.Mirror)
                st.copy(cli = v.copy(events = CodeCli.merge(v.events, listOf(fr.event)), loading = false, failed = false))
            else st.copy(cli = v.copy(remote = v.remote.apply(fr, nowMillis())))
        }
    }

    /** Called about once a second by the screen that shows the cards: requests past their time leave the list. */
    fun tickCli() {
        _state.update { st -> st.cli?.let { v -> v.remote.expire(nowMillis()).takeIf { it !== v.remote }?.let { st.copy(cli = v.copy(remote = it)) } } ?: st }
    }

    private fun remoteSend(body: (machineId: String, session: String) -> JsonObject, then: () -> Unit = {}) {
        val v = _state.value.cli ?: return
        val m = v.remote.machine ?: return
        if (!v.remote.ready || v.remote.sending) return
        _state.update { st -> st.cli?.let { st.copy(cli = it.copy(remote = it.remote.copy(sending = true))) } ?: st }
        viewModelScope.launch {
            try {
                val r = source.remoteMessage(m.id, body(m.id, v.session.id))
                _state.update { st -> st.cli?.let { st.copy(cli = it.copy(remote = it.remote.copy(sending = false, lastStatus = r.status.ifEmpty { "queued" }))) } ?: st }
                then()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { st -> st.cli?.let { st.copy(cli = it.copy(remote = it.remote.copy(sending = false))) } ?: st }
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            }
        }
    }

    private fun newNonce(): String = io.github.enricof64.eri.shared.history.CodeRemote.nonce({ kotlin.random.Random.nextLong(0, Long.MAX_VALUE) }, nowMillis())

    /** The composer: a prompt for the machine's live session. */
    fun cliSend(text: String) {
        val t = text.trim()
        if (t.isEmpty()) return
        remoteSend({ _, session -> io.github.enricof64.eri.shared.history.CodeRemote.promptBody(session, t, newNonce()) })
    }

    fun cliStop() = remoteSend({ _, session -> io.github.enricof64.eri.shared.history.CodeRemote.interruptBody(session, newNonce()) })

    /** [mode] is one of ERI Code's four; the screen asked for the confirmation before Semi-auto and Full-auto (as in ERI Code). */
    fun cliSetMode(mode: String) {
        if (mode !in io.github.enricof64.eri.shared.history.CodeRemote.MODES) return
        remoteSend({ _, session -> io.github.enricof64.eri.shared.history.CodeRemote.modeBody(session, mode, newNonce()) }) {
            _state.update { st -> st.cli?.let { st.copy(cli = it.copy(remote = it.remote.copy(mode = mode))) } ?: st }
        }
    }

    /** «Yes» / «Yes for this session» / «No» on a request; the card goes at once, the machine has the last word. */
    fun cliAnswer(requestId: String, allow: Boolean, remember: Boolean) {
        val v = _state.value.cli ?: return
        _state.update { st -> st.cli?.let { c -> st.copy(cli = c.copy(remote = c.remote.copy(requests = c.remote.requests.filterNot { it.request.id == requestId }))) } ?: st }
        val m = v.remote.machine ?: return
        viewModelScope.launch {
            try {
                source.remoteMessage(m.id, io.github.enricof64.eri.shared.history.CodeRemote.answerBody(v.session.id, requestId, allow, remember, newNonce()))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            }
        }
    }

    /** «Scollega»: from a session's screen or from the Macchine page; afterwards the lists are read again. */
    fun disconnectMachine(machineId: String) {
        viewModelScope.launch {
            try {
                source.remoteRevoke(machineId)
                refreshMachines()
                _state.value.cli?.session?.id?.let { loadRemote(it) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            }
        }
    }

    /** The machines for the Macchine page; nothing (and no entry point) unless the server enables remote control. */
    fun refreshMachines() {
        viewModelScope.launch {
            val ms = try {
                if (source.remoteConfig().enabled) source.remoteMachines() else emptyList()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                emptyList()
            }
            _state.update { it.copy(machines = ms, machinesOpen = it.machinesOpen && ms.isNotEmpty()) }
        }
    }

    fun openMachines() { _state.update { it.copy(machinesOpen = true) }; refreshMachines() }
    fun closeMachines() { _state.update { it.copy(machinesOpen = false) } }

    private suspend fun pollCli(id: String) {
        while (currentCoroutineContext().isActive) {
            delay(CLI_POLL_MS)
            readCli(id, first = false)
        }
    }

    private suspend fun readCli(id: String, first: Boolean) {
        try {
            var pages = 0
            while (pages++ < CLI_MAX_PAGES) {
                val from = _state.value.cli?.takeIf { it.session.id == id }?.events?.let(CodeCli::cursor) ?: return
                val page = source.cliEvents(id, from, CodeCli.PAGE_LIMIT).results
                _state.update { st ->
                    val v = st.cli
                    if (v != null && v.session.id == id) st.copy(cli = v.copy(events = CodeCli.merge(v.events, page), loading = false, failed = false)) else st
                }
                if (!CodeCli.hasMore(page)) break
            }
            _state.update { st -> st.cli?.takeIf { it.session.id == id }?.let { st.copy(cli = it.copy(loading = false)) } ?: st }
            if (first && cliAttached && cliJob?.isActive == true) pollCli(id)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (e is BrainApiException && e.status == 404) {
                _notices.tryEmit(CodeNotice.NotFound)
                _state.update { it.copy(cli = null) }
                refresh()
            } else _state.update { st ->
                st.cli?.takeIf { it.session.id == id }?.let { st.copy(cli = it.copy(loading = false, failed = it.events.isEmpty())) } ?: st
            }
        }
    }

    /** Deletes the mirror on the server (the terminal's own copy stays); the screen asked for the confirmation first. */
    fun deleteCli() {
        val v = _state.value.cli ?: return
        if (v.deleting) return
        _state.update { it.copy(cli = v.copy(deleting = true)) }
        viewModelScope.launch {
            try {
                source.deleteCli(v.session.id)
                cliJob?.cancel()
                cliJob = null
                _state.update { st -> st.copy(cli = null, sessions = st.sessions.filterNot { it.id == v.session.id }) }
                refresh()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { st -> st.copy(cli = st.cli?.copy(deleting = false)) }
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            }
        }
    }

    private fun accessOf(e: Exception): CodeAccess? = when {
        e is BrainApiException && e.status == 403 && e.code.startsWith("code.") -> CodeAccess.FORBIDDEN
        e is BrainApiException && e.code == "code.not_configured" -> CodeAccess.NOT_CONFIGURED
        else -> null
    }

    fun home() {
        stopListening()
        _state.update { it.copy(page = CodePage.HOME, open = null, form = null) }
        refresh()
    }

    /**
     * The chat view moved to another conversation (SPEC §91): stop following
     * this session (it goes on on the server) without reloading the list.
     */
    fun closeSession() {
        if (_state.value.open == null && _state.value.page != CodePage.SESSION) return
        stopListening()
        clearPendingFiles()
        _state.update { it.copy(page = CodePage.HOME, open = null) }
    }

    // ── new session ─────────────────────────────────────────────────────────

    /**
     * SPEC §78: «Apri sessione sul repo principale» from Second Brain's Lavoro:
     * the new-session form with the work project [projectId] already picked —
     * its local folder when the server holds the primary, else a clone of it.
     */
    fun newSessionFor(projectId: String) = newSession(preselect = projectId)

    /**
     * SPEC §147: «Manda a ERI Code» on an artifact — the form on the chat's project
     * [projectId] (null: the person picks it) with the artifact sent to the session;
     * [draft], the first message to finish, waits in the session's composer ([drafts]).
     */
    fun newSessionFromArtifact(projectId: String?, draft: String, artifactId: String, artifactTitle: String) =
        newSession(preselect = projectId, draft = draft, artifactId = ArtifactToCode.validId(artifactId), artifactTitle = artifactTitle,
            fallbackCheckout = true)

    /** SPEC §147: (conversation id of a new session, text for its composer); null = none waiting. */
    private val _drafts = MutableStateFlow<Pair<String, String>?>(null)
    val drafts: StateFlow<Pair<String, String>?> = _drafts.asStateFlow()

    /** The chat put the draft in the composer. */
    fun draftHandled() { _drafts.value = null }

    fun newSession(preselect: String? = null, draft: String = "", artifactId: String? = null, artifactTitle: String = "",
                   fallbackCheckout: Boolean = false) {
        _state.update {
            it.copy(page = CodePage.NEW, form = NewSessionForm(firstDraft = draft, artifactId = artifactId, artifactTitle = artifactTitle,
                pickProject = artifactId != null && preselect == null))
        }
        viewModelScope.launch {
            try {
                val catalog = source.catalog()
                val projects = catalog.projects
                val models = source.models()

                // Try to load unified catalog when in personal space (no work projects in catalog)
                var unified: List<CodeUnifiedProject> = emptyList()
                var filteredProjects = projects
                if (catalog.spaceProjects.isEmpty()) {
                    val all = runCatching { source.catalogAll() }.getOrNull()
                    val work = all?.projects.orEmpty().filter { it.space?.kind == "work" }
                    if (all != null && work.isNotEmpty()) {
                        // #30: one project list — a work project is one row (its folders, forks and
                        // worktrees inside it); here stay the folders of no project and those of
                        // personal-space projects
                        unified = work
                        val keep = all.unlinked.map { it.path }.toSet() +
                            all.projects.filter { it.space?.kind != "work" }.flatMap { p -> p.folders.map { it.path } }
                        filteredProjects = projects.filter { p -> p.path in keep }
                    }
                }

                // SPEC §125: a default that is a thinking variant selects its base with the variant's reasoning
                val start = CodeModelChoice.resolve(models.results, models.defaults["code_executor"]
                    ?: CodeModelChoice.forRole(models.results, "executor").firstOrNull { it.available }?.id)
                _state.update { s ->
                    val f = s.form ?: return@update s
                    val first = filteredProjects.firstOrNull()
                    s.copy(form = f.copy(
                        projects = filteredProjects, models = models.results, loading = false,
                        connections = catalog.connections,
                        spaceProjects = catalog.spaceProjects,
                        project = f.project ?: first?.path,
                        mode = if (first != null && !first.git) CodeSessionSource.DIRECT else f.mode,
                        executor = f.executor ?: start.model,
                        reasoning = if (f.executor != null) f.reasoning else start.reasoning,
                        unified = unified,
                    ))
                }
                if (preselect != null) {
                    val local = projects.firstOrNull { it.projectId == preselect || it.project?.id == preselect }
                    when {
                        local != null -> pickProject(local.path)
                        catalog.spaceProjects.any { it.id == preselect && it.clone } -> pickWorkClone(preselect)
                        fallbackCheckout -> {
                            // SPEC §147: a personal project — its folder from the project's checkout
                            val co = try {
                                source.checkout(preselect)
                            } catch (e: CancellationException) {
                                throw e
                            } catch (e: Exception) {
                                null
                            }
                            val path = ArtifactToCode.folderFor(projects, preselect, co)
                            if (path != null) pickProject(path) else editForm { it.copy(pickProject = true) }
                        }
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val access = accessOf(e)
                _state.update { s -> s.copy(access = access ?: s.access, form = s.form?.copy(loading = false, error = describe(e))) }
            }
        }
    }

    fun editForm(f: (NewSessionForm) -> NewSessionForm) = _state.update { s -> s.copy(form = s.form?.let { f(it).normalized() }) }

    // ── new project (SPEC §112) ──────────────────────────────────────────

    private var newProjectJob: Job? = null
    /** How often a pending creation is read again (tests set 0). */
    var newProjectPollMs: Long = 2_000L

    /** «Nuovo progetto»: the sheet, with the personal context's default space loaded (SPEC §126). */
    fun openNewProject() {
        _state.update { it.copy(newProject = NewProjectUi()) }
        viewModelScope.launch {
            val default = try { source.projectsSpace() } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
            val spaces = try { source.spaces() } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
            val base = try { source.webBase() } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
            val spaceId = default?.id
            val (conns, personal) = loadSpaceConnections(spaceId)
            _state.update { s -> s.copy(newProject = s.newProject?.let { np ->
                np.copy(connections = conns, personalConnections = personal, spaces = spaces, webBase = base,
                    form = np.form.copy(spaceId = spaceId,
                        connectionId = if (np.form.connectionId == null && conns.isNotEmpty()) conns.first().id else np.form.connectionId))
            }) }
        }
    }

    /** The forge connections of [spaceId] (work space: own + linked), and the profile's own personal ones. */
    private suspend fun loadSpaceConnections(spaceId: String?): Pair<List<CodeForgeConnection>, List<CodeForgeConnection>> {
        val workId = spaceId?.takeIf { it.startsWith("ws_") }
        val conns = try { source.connections(workId) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
        val personal = if (workId == null) conns
            else try { source.connections(null) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
        return conns to personal
    }

    /** «Dove: <spazio>»: switching reloads that space's connections and resets the chosen one. */
    fun selectNewProjectSpace(spaceId: String) {
        val np = _state.value.newProject ?: return
        if (np.form.spaceId == spaceId) return
        _state.update { it.copy(newProject = np.copy(form = np.form.copy(spaceId = spaceId, connectionId = null), connectionNotLinked = false)) }
        viewModelScope.launch {
            val (conns, personal) = loadSpaceConnections(spaceId)
            _state.update { s -> s.copy(newProject = s.newProject?.let { np2 ->
                if (np2.form.spaceId != spaceId) np2 else np2.copy(connections = conns, personalConnections = personal,
                    form = np2.form.copy(connectionId = conns.firstOrNull()?.id))
            }) }
        }
    }

    fun editNewProject(f: (NewProjectForm) -> NewProjectForm) = _state.update { s ->
        s.copy(newProject = s.newProject?.let { it.copy(form = f(it.form), formError = null) })
    }

    /** Send (or send again, «Riprova»): the server is idempotent, so a retry never duplicates anything. */
    fun submitNewProject() {
        val np = _state.value.newProject ?: return
        NewProjectFormLogic.validate(np.form)?.let { err ->
            _state.update { it.copy(newProject = np.copy(formError = err)) }
            return
        }
        val req = NewProjectFormLogic.toRequest(np.form)
        _state.update { it.copy(newProject = np.copy(phase = NewProjectPhase.SUBMITTING, error = null, approval = null, connectionNotLinked = false)) }
        newProjectJob?.cancel()
        newProjectJob = viewModelScope.launch {
            try {
                // the sheet stays open when it's done: the result card shows the folder and where to go next
                NewProjectRunner(source::newProject, source::newProjectStatus, pollMs = newProjectPollMs)
                    .run(req) { r -> _state.update { s -> s.copy(newProject = s.newProject?.with(r)) } }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (e is BrainApiException && e.code == "code.connection_not_linked") {
                    _state.update { s -> s.copy(newProject = s.newProject?.copy(phase = NewProjectPhase.FORM, connectionNotLinked = true)) }
                } else {
                    _state.update { s -> s.copy(newProject = s.newProject?.copy(phase = NewProjectPhase.ERROR, error = describe(e))) }
                }
            }
        }
    }

    /** «Apri sessione» on the done card: close the sheet and follow the session it created. */
    fun openCreatedSession() {
        val sid = _state.value.newProject?.result?.sessionId ?: return
        newProjectJob?.cancel()
        newProjectJob = null
        _state.update { it.copy(newProject = null) }
        open(sid)
    }

    /** «Approva» / «Nega» on the inline card; the polling started by [submitNewProject] follows the outcome. */
    fun decideNewProjectApproval(approve: Boolean) {
        val np = _state.value.newProject ?: return
        val card = np.approval ?: return
        val nonce = card.nonce ?: return
        _state.update { it.copy(newProject = np.copy(deciding = true)) }
        viewModelScope.launch {
            try {
                source.decideApproval(card.id, if (approve) "approve" else "deny", nonce)
                _state.update { s -> s.copy(newProject = s.newProject?.let {
                    it.copy(deciding = false, approval = it.approval?.copy(status = if (approve) "approved" else "denied"))
                }) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { s -> s.copy(newProject = s.newProject?.copy(deciding = false, error = describe(e))) }
            }
        }
    }

    fun closeNewProject() {
        newProjectJob?.cancel()
        newProjectJob = null
        _state.update { it.copy(newProject = null) }
        refresh()
    }

    // ── local forks of a project (SPEC §86) ─────────────────────────────

    private fun setForks(path: String, f: (ForkPanel) -> ForkPanel) = _state.update { s ->
        s.copy(form = s.form?.let { fm -> fm.copy(forks = fm.forks + (path to f(fm.forks[path] ?: ForkPanel()))) })
    }

    /** The «N fork attivi» chip: open (loading the list once) or close. */
    fun toggleForks(path: String) {
        val cur = _state.value.form?.forks?.get(path) ?: ForkPanel()
        setForks(path) { it.copy(open = !cur.open) }
        if (!cur.open && cur.data == null) loadForks(path)
    }

    private fun loadForks(path: String, fresh: Boolean = false) = viewModelScope.launch {
        setForks(path) { it.copy(loading = it.data == null, error = null) }
        try {
            val d = source.forks(path, fresh)
            setForks(path) { it.copy(loading = false, data = d) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            setForks(path) { it.copy(loading = false, error = describe(e)) }
        }
    }

    /** «Pulisci» one fork ([fork]) or «Pulisci i fork uniti» (null): the server applies the safe rules. */
    fun cleanForks(path: String, fork: String?) {
        val cur = _state.value.form?.forks?.get(path) ?: return
        if (cur.busy) return
        setForks(path) { it.copy(busy = true) }
        viewModelScope.launch {
            try {
                val r = source.cleanForks(path, listOfNotNull(fork))
                _notices.tryEmit(CodeNotice.ForksCleaned(r.removed.size, r.skipped.size, r.errors.size))
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            }
            setForks(path) { it.copy(busy = false) }
            loadForks(path, fresh = true)
        }
    }

    /**
     * Step 1 → 2: picking a project picks its natural source — a branch off the
     * local repository, or the folder itself when it is not a git repository.
     */
    fun pickProject(path: String) = editForm { f ->
        val p = f.projects.firstOrNull { it.path == path }
        val direct = p != null && !p.git
        f.copy(project = path, step = NewSessionStep.SOURCE, pickProject = false,
            mode = if (direct) CodeSessionSource.DIRECT else CodeSessionSource.WORKTREE,
            source = if (direct) CodeSourceKind.DIRECT else CodeSourceKind.LOCAL, remoteConnection = null)
    }

    /** Step 1 → 2 for a repository that is not on the server yet: clone it from a forge. */
    fun pickClone() = editForm { f ->
        f.copy(step = NewSessionStep.SOURCE, mode = CodeSessionSource.CLONE, source = CodeSourceKind.CLONE,
            cloneConnection = f.cloneConnection ?: f.connections.firstOrNull()?.id)
    }

    /**
     * Step 1 → 2 in a work space: clone [projectId]'s primary through a connection
     * of the space (SPEC §55.2); owner and name are read from the primary's URL.
     */
    fun pickWorkClone(projectId: String) = editForm { f ->
        val sp = f.spaceProjects.firstOrNull { it.id == projectId }
        val (owner, repo) = CodeText.ownerRepo(sp?.primary)
        f.copy(step = NewSessionStep.SOURCE, mode = CodeSessionSource.CLONE, source = CodeSourceKind.CLONE, workProject = projectId,
            cloneConnection = f.cloneConnection ?: f.connections.firstOrNull()?.id, cloneOwner = owner, cloneRepo = repo)
    }

    /** Step 1 → 2 for an empty new project. */
    fun pickNewProject() = editForm { f -> f.copy(step = NewSessionStep.SOURCE, mode = CodeSessionSource.NEW, source = CodeSourceKind.NEW) }

    /** Step 2: where the code comes from ([CodeSourceKind]); [connectionId] for a forge remote. */
    fun pickSource(kind: String, connectionId: String? = null) = editForm { f ->
        when (kind) {
            CodeSourceKind.REMOTE -> f.copy(source = kind, mode = CodeSessionSource.WORKTREE, remoteConnection = connectionId)
            CodeSourceKind.DIRECT -> f.copy(source = kind, mode = CodeSessionSource.DIRECT, remoteConnection = null)
            else -> f.copy(source = CodeSourceKind.LOCAL, mode = if (f.selectedProject?.git == false) CodeSessionSource.DIRECT else CodeSessionSource.WORKTREE,
                remoteConnection = null)
        }
    }

    /** Back from step 2 to the project list (the «New session» page's back arrow). */
    fun backToProjects() = editForm { it.copy(step = NewSessionStep.PROJECT, error = null) }

    fun toggleSettings() = editForm { it.copy(showSettings = !it.showSettings) }

    /** Semi-auto/Full-auto modes ask a confirm step first ([confirmAuto]); the others create right away. */
    fun create() {
        val f = _state.value.form ?: return
        if (!f.canCreate) return
        if (f.codeMode in CodeMode.AUTO) {
            editForm { it.copy(confirmAuto = true) }
            return
        }
        doCreate(f, autoConfirmed = false)
    }

    /** The owner confirmed Semi-auto/Full-auto mode's warning: create with `auto_confirmed: true`. */
    fun confirmAuto() {
        val f = _state.value.form ?: return
        editForm { it.copy(confirmAuto = false) }
        if (!f.canCreate || f.codeMode !in CodeMode.AUTO) return
        doCreate(f, autoConfirmed = true)
    }

    fun cancelAuto() = editForm { it.copy(confirmAuto = false) }

    private fun doCreate(f: NewSessionForm, autoConfirmed: Boolean) {
        editForm { it.copy(creating = true, error = null) }
        viewModelScope.launch {
            try {
                val s = source.create(f.request(autoConfirmed))
                _state.update { it.copy(form = null, sessions = listOf(s) + it.sessions.filterNot { x -> x.id == s.id }) }
                val cid = s.conversationId
                if (f.firstDraft.isNotBlank() && cid != null) _drafts.value = cid to f.firstDraft
                when (s.fullAuto?.status) {
                    "approval_pending" -> _notices.tryEmit(CodeNotice.FullAutoApprovalPending)
                    "unavailable" -> _notices.tryEmit(CodeNotice.FullAutoUnavailable(s.fullAuto?.reason.orEmpty()))
                    else -> Unit
                }
                open(s.id, s)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                editForm { it.copy(creating = false, error = describe(e)) }
            }
        }
    }

    // ── one session ─────────────────────────────────────────────────────────

    /** Opens a session (from the list, a notification `brain://code/<id>`, or right after creating it). */
    fun open(id: String, known: CodeSession? = null) {
        stopListening()
        val placeholder = known ?: _state.value.sessions.firstOrNull { it.id == id } ?: CodeSession(id = id)
        _state.update { it.copy(page = CodePage.SESSION, open = OpenSession(placeholder), form = null) }
        viewModelScope.launch {
            try {
                // a runner that does not answer must not leave the screen on its spinner
                val started = withTimeout(OPEN_TIMEOUT_MS) {
                    val s = source.session(id)
                    // a Full-auto switch asked earlier (or at creation) and not decided yet: its card again
                    updateOpen(id) { it.copy(session = s, modePending = CodeApprovals.FULL_AUTO in s.approvals,
                        hostPending = CodeApprovals.HOST_ACCESS in s.approvals) }
                    if (s.status != CodeStatus.PENDING_APPROVAL && s.status != CodeStatus.DENIED) {
                        val snap = source.snapshot(id, 0)
                        updateOpen(id) { it.copy(live = CodeReducer.applyAll(it.live, snap.events), loading = false, loadFailed = false) }
                        true
                    } else {
                        updateOpen(id) { it.copy(loading = false, loadFailed = false) }
                        if (s.status == CodeStatus.PENDING_APPROVAL) pollUntilStarted(id)
                        false
                    }
                }
                if (started) listen(id)
                refreshApprovals(id)
                loadCapabilities(id)
                loadModels(id)
                if (openOf(id)?.hasPlan == true) loadPlan()
            } catch (e: TimeoutCancellationException) {
                updateOpen(id) { it.copy(loading = false, loadFailed = true) }
                _notices.tryEmit(CodeNotice.LoadTimeout)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val access = accessOf(e)
                if (access != null) {
                    _state.update { it.copy(access = access, page = CodePage.HOME, open = null) }
                } else if (e is BrainApiException && e.status == 404) {
                    _notices.tryEmit(CodeNotice.NotFound)
                    _state.update { it.copy(page = CodePage.HOME, open = null) }
                    refresh()
                } else {
                    updateOpen(id) { it.copy(loading = false, loadFailed = true) }
                    _notices.tryEmit(CodeNotice.Error(describe(e)))
                }
            }
        }
    }

    /** SPEC §125: the list behind the composer's model chip (none on failure: no chip, nothing else changes). */
    private fun loadModels(id: String) = viewModelScope.launch {
        val rows = runCatching { source.models().results }.getOrNull() ?: return@launch
        updateOpen(id) { it.copy(models = rows) }
    }

    private fun loadCapabilities(id: String) = viewModelScope.launch {
        val caps = runCatching { source.capabilities() }.getOrNull() ?: CodeCapabilities()
        updateOpen(id) { it.copy(capabilities = caps) }
    }

    /** Follows the event stream from the last seq seen; reconnects with a back-off. */
    private fun listen(id: String) {
        if (!inForeground) return
        streamJob?.cancel()
        streamJob = viewModelScope.launch {
            var backoff = 1_000L
            while (isActive) {
                try {
                    val from = openOf(id)?.live?.seq ?: return@launch
                    source.events(id, from).collect { ev ->
                        backoff = 1_000L
                        updateOpen(id) { it.copy(connected = true) }
                        if (ev != null) onEvent(id, ev)
                    }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    if (e is BrainApiException && e.status == 404) return@launch
                }
                updateOpen(id) { it.copy(connected = false) }
                delay(backoff)
                backoff = (backoff * 2).coerceAtMost(15_000L)
            }
        }
    }

    private fun onEvent(id: String, ev: JsonObject) {
        updateOpen(id) { it.copy(live = CodeReducer.apply(it.live, ev)) }
        when ((ev["type"] as? JsonPrimitive)?.contentOrNull) {
            "approval_pending", "approval_resolved" -> refreshApprovals(id)
            "done" -> { refreshSession(id); if (openOf(id)?.diff != null) loadDiff() }
            "finished" -> { refreshSession(id); updateOpen(id) { it.copy(prPending = false) } }
            // the documents change with the plan: re-read them (the tab shows the live plan meanwhile)
            "plan" -> if (openOf(id)?.planDocs != null || openOf(id)?.tab == CodeTab.PLAN) loadPlan()
            "mode" -> refreshSession(id)
            // SPEC §125: the header names the new model from the session's `model_info`
            "model" -> refreshSession(id)
            "host_access" -> refreshSession(id)
            "net_access" -> refreshSession(id)
            "budget_warning" -> {
                // SPEC §97: «mancano 5 min» before a limit stops the run
                val remaining = (ev["remaining"] as? JsonPrimitive)?.contentOrNull?.toIntOrNull() ?: 0
                val unit = (ev["unit"] as? JsonPrimitive)?.contentOrNull
                _notices.tryEmit(if (unit == "s") CodeNotice.BudgetWarning(minutes = maxOf(1, remaining / 60))
                                 else CodeNotice.BudgetWarning(calls = remaining))
            }
            "pr_status", "merged", "extended" -> refreshSession(id)
            "risky_action" -> {
                val what = (ev["what"] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }
                if (what != null) _notices.tryEmit(CodeNotice.RiskyAction(what))
            }
        }
    }

    private fun refreshSession(id: String) = viewModelScope.launch {
        runCatching { source.session(id) }.getOrNull()?.let { s ->
            updateOpen(id) { it.copy(session = s) }
            _state.update { st -> st.copy(sessions = st.sessions.map { x -> if (x.id == id) s else x }) }
        }
    }

    /** A direct session waits for the phone: nothing runs (and streams) until it is approved. */
    private fun pollUntilStarted(id: String) {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            while (isActive) {
                delay(3_000)
                val s = runCatching { source.session(id) }.getOrNull() ?: continue
                updateOpen(id) { it.copy(session = s) }
                refreshApprovals(id)
                if (s.status != CodeStatus.PENDING_APPROVAL) {
                    if (s.status != CodeStatus.DENIED && s.status != CodeStatus.ERROR) listen(id)
                    return@launch
                }
            }
        }
    }

    /** Links each pending key to its phone request and asks whether THIS device may answer it. */
    private fun refreshApprovals(id: String) {
        approvalsJob?.cancel()
        approvalsJob = viewModelScope.launch {
            repeat(12) { attempt ->
                val o = openOf(id) ?: return@launch
                val keys = o.pendingKeys
                if (keys.isEmpty()) {
                    updateOpen(id) { it.copy(approvals = emptyMap()) }
                    return@launch
                }
                var map = o.session.approvals
                if (keys.any { it !in map }) {
                    // the server links the phone request a moment after the event
                    runCatching { source.session(id) }.getOrNull()?.let { s ->
                        updateOpen(id) { it.copy(session = s) }
                        map = s.approvals
                    }
                }
                val out = keys.associateWith { k ->
                    val aid = map[k]
                    if (aid == null) CodeApprovalUi.Preparing
                    else try {
                        CodeApprovals.state(aid, source.approval(aid), forbidden = false, nowMillis = now())
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        CodeApprovals.state(aid, null, forbidden = true, nowMillis = now())
                    }
                }
                // a decided Full-auto switch / server access leaves no card: the toast and the session tell the outcome
                val modeDone = out[CodeApprovals.FULL_AUTO] is CodeApprovalUi.Decided
                val hostDone = out[CodeApprovals.HOST_ACCESS] is CodeApprovalUi.Decided
                updateOpen(id) {
                    it.copy(approvals = out.filterKeys { k -> !(k == CodeApprovals.FULL_AUTO && modeDone) && !(k == CodeApprovals.HOST_ACCESS && hostDone) },
                        modePending = it.modePending && !modeDone, hostPending = it.hostPending && !hostDone)
                }
                if (out.values.none { it is CodeApprovalUi.Preparing }) return@launch
                delay(if (attempt < 4) 500L else 1_500L)
            }
        }
    }

    fun selectTab(tab: CodeTab) {
        updateOpenCurrent { it.copy(tab = tab) }
        if (tab == CodeTab.CHANGES) loadDiff()
        if (tab == CodeTab.PLAN && _state.value.open?.planDocs == null) loadPlan()
    }

    // ── session modes: plan, review, mode switch (SPEC §25.16) ──────────────

    /** The plan and its Markdown documents; 404 `code.plan_none` = no plan yet (not an error). */
    fun loadPlan() {
        val o = _state.value.open ?: return
        val id = o.session.id
        updateOpen(id) { it.copy(planDocs = (it.planDocs ?: PlanDocsState()).copy(loading = true, error = null)) }
        viewModelScope.launch {
            try {
                val r = source.plan(id)
                updateOpen(id) { cur ->
                    cur.copy(
                        planDocs = PlanDocsState(false, r.docs),
                        // the stream is newer than this answer once it has told a plan
                        live = if (cur.live.plan == null && r.plan != null) cur.live.copy(plan = r.plan) else cur.live,
                    )
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val none = e is BrainApiException && (e.code == "code.plan_none" || e.status == 404)
                updateOpen(id) { it.copy(planDocs = PlanDocsState(false, null, if (none) null else describe(e))) }
            }
        }
    }

    /** Approve (starts the execution), ask for changes ([feedback] required), or reject the proposed plan. */
    fun reviewPlan(action: String, feedback: String = "") {
        val o = _state.value.open ?: return
        val body = CodePlans.review(action, feedback) ?: return
        if (!o.canReview) return
        val id = o.session.id
        act(id, "review") {
            val r = source.reviewPlan(id, body.action, body.feedback)
            (r["plan"] as? JsonObject)?.let { p ->
                runCatching { io.github.enricof64.eri.shared.model.BrainJson.decodeFromJsonElement(CodePlan.serializer(), p) }.getOrNull()
            }?.let { p -> updateOpen(id) { it.copy(live = it.live.copy(plan = CodePlans.merge(it.live.plan ?: it.session.plan, p))) } }
            _notices.tryEmit(when (body.action) {
                "approve" -> CodeNotice.PlanApproved
                "revise" -> CodeNotice.PlanRevising
                else -> CodeNotice.PlanRejected
            })
            if (body.action != "reject") ensureListening(id)
            refreshSession(id)
        }
    }

    /**
     * Switch to [target] code mode (SPEC §25, ticket #42): the composer chip is the ONE switch.
     * A project without OpenSpec answers 422 `code.openspec_consent`: the screen asks, then
     * [confirmModeConsent] retries. Semi-auto/Full-auto need [confirmed] (the chip's confirm step).
     * Full-auto never switches at once: the answer carries `status: "approval_pending"` and the
     * session stays in Semi-auto until the phone approves it (a later `mode` event moves it on).
     */
    fun changeMode(target: String, openspecInit: Boolean = false, confirmed: Boolean = false) {
        val o = _state.value.open ?: return
        if (target == o.codeMode) return  // Already in this mode
        val id = o.session.id
        if (openOf(id)?.busy != null) return
        updateOpen(id) { it.copy(busy = "mode", modeConsent = null) }
        viewModelScope.launch {
            try {
                val r = source.setCodeMode(id, target, planTasks = null,
                    openspecInit = if (openspecInit) true else null, confirmed = if (confirmed) true else null)
                if (r.status == "approval_pending") {
                    // the card shows here at once, from the answer: no wait for the event stream or a push
                    updateOpen(id) {
                        it.copy(modePending = true, session = r.approvalId?.let { aid ->
                            it.session.copy(approvals = it.session.approvals + (CodeApprovals.FULL_AUTO to aid))
                        } ?: it.session)
                    }
                    _notices.tryEmit(CodeNotice.FullAutoApprovalPending)
                    refreshApprovals(id)
                    refreshSession(id)
                } else {
                    // Update session with the response, which carries code_mode and code_modes
                    updateOpen(id) {
                        it.copy(session = it.session.copy(
                            codeMode = r.codeMode ?: target,
                            codeModes = r.codeModes.ifEmpty { it.session.codeModes }),
                            live = it.live.copy(codeMode = r.codeMode ?: target))
                    }
                    _notices.tryEmit(CodeNotice.ModeChanged(target))
                    refreshSession(id)
                    if (target == CodeMode.PLAN) loadPlan()
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (e is BrainApiException && e.code == "code.openspec_consent" && !openspecInit) {
                    updateOpen(id) { it.copy(modeConsent = target) }
                } else if (e is BrainApiException && e.code == "code.mode_full_auto") {
                    _notices.tryEmit(CodeNotice.FullAutoUnavailable(e.message))
                } else {
                    _notices.tryEmit(CodeNotice.Error(describe(e)))
                }
            } finally {
                updateOpen(id) { it.copy(busy = null) }
            }
        }
    }

    /**
     * SPEC §125: pick another model in the composer (between prompts). It starts
     * from its own reasoning start option; a paid model asks the paid confirmation first.
     */
    fun changeModel(modelId: String, confirmed: Boolean = false) {
        val o = _state.value.open ?: return
        if (!o.canChangeModel || modelId == o.currentModel.model) return
        val m = o.models.firstOrNull { it.id == modelId } ?: return
        if (!m.available) return
        if (m.paid && !confirmed) {
            updateOpen(o.session.id) { it.copy(paidSwitch = m) }
            return
        }
        postModel(o.session.id, CodeModelChangeRequest(model = modelId, reasoning = CodeModelChoice.start(m)))
    }

    fun confirmPaidSwitch() {
        val m = _state.value.open?.paidSwitch ?: return
        updateOpenCurrent { it.copy(paidSwitch = null) }
        changeModel(m.id, confirmed = true)
    }

    fun cancelPaidSwitch() = updateOpenCurrent { it.copy(paidSwitch = null) }

    /**
     * SPEC §193: the advisor of this session — an API model the agent may consult for a second opinion. [modelId]
     * null = off. Any time (it applies from the next message); an API model asks the paid confirmation first.
     */
    fun changeAdvisor(modelId: String?, confirmed: Boolean = false) {
        val o = _state.value.open ?: return
        if (o.closed) return
        if (modelId == null) { postAdvisor(o.session.id, false, null); return }
        val m = o.models.firstOrNull { it.id == modelId && it.paid && it.available } ?: return
        if (!confirmed) {
            updateOpen(o.session.id) { it.copy(paidAdvisor = m) }
            return
        }
        postAdvisor(o.session.id, true, modelId)
    }

    fun confirmPaidAdvisor() {
        val m = _state.value.open?.paidAdvisor ?: return
        updateOpenCurrent { it.copy(paidAdvisor = null) }
        changeAdvisor(m.id, confirmed = true)
    }

    fun cancelPaidAdvisor() = updateOpenCurrent { it.copy(paidAdvisor = null) }

    private fun postAdvisor(id: String, enabled: Boolean, model: String?) = act(id, "advisor") {
        // 422 `code.advisor_model`, 402 `code.budget_exceeded`: the error shows, nothing changes
        val a = source.setAdvisor(id, enabled, model)
        updateOpen(id) { it.copy(session = it.session.copy(advisor = a, paid = it.session.paid || a.enabled)) }
        refreshSession(id)
    }

    /** SPEC §125: another reasoning option for the same model (no `model` sent). */
    fun changeReasoning(option: String) {
        val o = _state.value.open ?: return
        if (!o.canChangeModel || option == o.currentModel.reasoning) return
        if (option !in CodeModelChoice.options(o.models, o.currentModel.model)) return
        postModel(o.session.id, CodeModelChangeRequest(reasoning = option))
    }

    private fun postModel(id: String, body: CodeModelChangeRequest) = act(id, "model") {
        // 409 (working/closed), 422 `code.model`, 402 `code.budget_exceeded`: the error shows, nothing changes
        val s = source.setModel(id, body)
        updateOpen(id) { it.copy(session = it.session.copy(model = s.model ?: it.session.model,
            plannerModel = s.plannerModel ?: it.session.plannerModel,
            modelInfo = s.modelInfo ?: it.session.modelInfo, plannerModelInfo = s.plannerModelInfo ?: it.session.plannerModelInfo)) }
        refreshSession(id)
    }

    fun confirmModeConsent() {
        val target = _state.value.open?.modeConsent ?: return
        updateOpenCurrent { it.copy(modeConsent = null) }
        changeMode(target, openspecInit = true)
    }

    fun cancelModeConsent() = updateOpenCurrent { it.copy(modeConsent = null) }


    fun loadDiff() {
        val o = _state.value.open ?: return
        val id = o.session.id
        updateOpen(id) { it.copy(diff = (it.diff ?: DiffState()).copy(loading = true, error = null)) }
        viewModelScope.launch {
            try {
                val d = source.diff(id)
                updateOpen(id) { it.copy(diff = DiffState(false, DiffParser.parse(d.diff), d.truncated)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                updateOpen(id) { it.copy(diff = DiffState(false, emptyList(), false, describe(e))) }
            }
        }
    }

    /**
     * The composer's only entry point for an open session (SPEC §91's Android
     * side, [ChatHome.CodePane]'s `onSend`). A LEADING `!` (and only a leading
     * one — [CodeChat.directExecCommand], "fix! this" is an ordinary message)
     * means «run this on the server directly»: the owner's own `!` keystroke
     * is itself the authorization (SPEC §27.10), so this skips the model
     * entirely — no title, no pending attachment, no follow-up delivery —
     * and calls [directExec] instead. Mirrors code.js's `send()`/`directExec`
     * from PR #266 exactly, including the one asymmetry: the caller should
     * clear its composer text on `true`, but NOT on `false` (busy, or a
     * work-space session's courtesy refusal — [CodeNotice.DirectExecSpace] —
     * so the owner can see and fix what they typed).
     */
    fun send(text: String, delivery: String = "prompt"): Boolean {
        val o = _state.value.open ?: return false
        val t = text.trim()
        val cmd = CodeChat.directExecCommand(t)
        if (cmd != null) {
            if (!CodeChat.directExecAllowed(o.session)) {
                _notices.tryEmit(CodeNotice.DirectExecSpace)
                return false
            }
            directExec(cmd)
            return true
        }
        val files = _pendingFiles.value
        if (t.isEmpty() && files.isEmpty()) return false
        // a files-only message (SPEC §25.18): the server needs a text
        val body = t.ifEmpty { "(allegati)" }
        if (o.session.awaitingFirstMessage) {
            // the first message is the task (SPEC §28.5): it also titles the session
            val title = body.lineSequence().first().take(80)
            _state.update { s -> s.copy(open = s.open?.takeIf { it.session.id == o.session.id }?.let {
                it.copy(session = it.session.copy(awaitingFirstMessage = false, title = title)) } ?: s.open) }
        }
        val d = if (o.active && delivery == "prompt") "follow_up" else delivery
        val id = o.session.id
        val names = files.map { it.name }
        act(id, "message") {
            files.forEach { f -> source.uploadFile(id, f.name, f.bytes) }
            source.message(id, body, d, names)
            if (names.isNotEmpty()) _pendingFiles.value = emptyList()
            ensureListening(id)
        }
        return true
    }

    /**
     * SPEC §27.10: calls brain-assist's already-deployed, already-tested bypass
     * endpoint straight away (`CodeApi.directExec`, `routes.py`'s `direct_exec`
     * ~line 735) — same capability gate, same hard refusals, same execution
     * path and audit trail as a normal `host_exec` approval, skipping only the
     * phone-tap wait. Only [send] calls this, after it parsed the leading `!`
     * and confirmed this is not a work-space session (a courtesy only: the
     * server's `require_owner` re-checks the real fact twice more below it,
     * never trusting the client). The result is shown in a dialog ([OpenSession.
     * directExecOutput]), never written into the session's turns.
     *
     * A refusal (`code.direct_exec_host_off`, `_forbidden`, `_owner`, `_space`,
     * `code.state`…) is almost always a 403/409 — caught HERE and shown in that
     * same dialog, not let fall through to [act]'s generic catch: [describe]'s
     * own `isAuth` branch treats every 403 as "authentication error" before it
     * ever looks at the server's actual (useful) refusal reason, which would
     * bury exactly the text the owner needs to read. A network failure or a
     * stale token (401) is NOT caught here: those are app-wide conditions
     * ([act]'s toast, [io.github.enricof64.eri.ui.account.WithTokenBanner]) and must be handled the same
     * way every other call in this ViewModel already handles them.
     */
    private fun directExec(command: String) {
        val o = _state.value.open ?: return
        val id = o.session.id
        _notices.tryEmit(CodeNotice.DirectExecRunning)
        act(id, "direct-exec") {
            val text = try {
                val r = source.directExec(id, command)
                (r["output"] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: (r["error"] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }
                    ?: "(no output)"
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                if (e.isNetwork || e.status == 401) throw e
                e.message
            }
            updateOpen(id) { it.copy(directExecOutput = text.take(4000)) }
        }
    }

    /** The owner closed the `!` result dialog. */
    fun dismissDirectExecOutput() = updateOpenCurrent { it.copy(directExecOutput = null) }

    fun abort() {
        val o = _state.value.open ?: return
        act(o.session.id, "abort") { source.abort(o.session.id) }
    }

    /** «Compatta ora» (the ring's popover): the divider and the new value come on the stream. */
    fun compact() {
        val o = _state.value.open ?: return
        if (!o.canCompact) return
        val id = o.session.id
        updateOpen(id) { it.copy(busy = "compact") }
        viewModelScope.launch {
            try {
                source.compact(id)
                ensureListening(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(if (e is BrainApiException && e.status == 409) CodeNotice.CompactRefused(e.code)
                    else CodeNotice.Error(describe(e)))
            } finally {
                updateOpen(id) { it.copy(busy = null) }
            }
        }
    }

    fun requestHostAccess() {
        val o = _state.value.open ?: return
        val id = o.session.id
        updateOpen(id) { it.copy(busy = "host_access") }
        viewModelScope.launch {
            try {
                val r = source.hostAccess(id, enable = true)
                if ((r["status"] as? JsonPrimitive)?.contentOrNull == "approval_pending") {
                    val aid = (r["approval_id"] as? JsonPrimitive)?.contentOrNull
                    // the card shows here at once, from the answer: no wait for a push
                    updateOpen(id) {
                        it.copy(hostPending = true, session = aid?.let { a ->
                            it.session.copy(approvals = it.session.approvals + (CodeApprovals.HOST_ACCESS to a))
                        } ?: it.session)
                    }
                    _notices.tryEmit(CodeNotice.HostAccessRequested)
                    refreshApprovals(id)
                }
                refreshSession(id)
                ensureListening(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            } finally {
                updateOpen(id) { it.copy(busy = null) }
            }
        }
    }

    fun revokeHostAccess() {
        val o = _state.value.open ?: return
        val id = o.session.id
        updateOpen(id) { it.copy(busy = "host_access") }
        viewModelScope.launch {
            try {
                source.hostAccess(id, enable = false)
                ensureListening(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            } finally {
                updateOpen(id) { it.copy(busy = null) }
            }
        }
    }

    /** «Revoca internet» (SPEC §138.2): no approval, it only takes power away. */
    fun revokeNet() {
        val o = _state.value.open ?: return
        act(o.session.id, "net_access") { source.revokeNet(o.session.id); refreshSession(o.session.id) }
    }

    fun resume() {
        val o = _state.value.open ?: return
        act(o.session.id, "resume") { source.resume(o.session.id); ensureListening(o.session.id) }
    }

    /** The app went to the background: stop following the open session, so the
     *  server pushes its approvals to the phone instead (SPEC §26.3). The screen keeps its state. */
    fun onBackground() {
        inForeground = false
        stopListening()
    }

    /** Back in the foreground: follow the open session again, from the last seq seen. */
    fun onForeground() {
        if (inForeground) return
        inForeground = true
        val o = _state.value.open ?: return
        val id = o.session.id
        when (o.session.status) {
            CodeStatus.PENDING_APPROVAL -> pollUntilStarted(id)
            CodeStatus.DENIED -> Unit
            else -> if (!o.loading) ensureListening(id)
        }
        refreshApprovals(id)
    }

    fun runCheck() {
        val o = _state.value.open ?: return
        val id = o.session.id
        updateOpen(id) { it.copy(checking = true) }
        viewModelScope.launch {
            try {
                val r = source.check(id)
                updateOpen(id) { it.copy(checking = false, live = it.live.copy(check = r)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                updateOpen(id) { it.copy(checking = false) }
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            }
        }
    }

    /** `keep` (commit on the branch), `discard`, or `pr` (push + draft PR after the phone approval). */
    fun finish(action: String, connectionId: String? = null) {
        val o = _state.value.open ?: return
        val id = o.session.id
        act(id, action) {
            val publish = action == CodeApprovals.PUBLISH
            val r = source.finish(id, CodeFinishRequest(action, connectionId = connectionId,
                repoName = if (publish) o.session.path else null, private = if (publish) true else null))
            if (r.status == "approval_pending") {
                updateOpen(id) { it.copy(prPending = true, pendingFinishKey = action) }
                _notices.tryEmit(CodeNotice.PrRequested)
                refreshSession(id).join()
                refreshApprovals(id)
                pollPr(id)
            } else {
                _notices.tryEmit(if (action == "discard") CodeNotice.Discarded else CodeNotice.Kept)
                refreshSession(id)
            }
        }
    }

    private fun pollPr(id: String) {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            while (isActive && openOf(id)?.prPending == true) {
                delay(3_000)
                val s = runCatching { source.session(id) }.getOrNull() ?: continue
                updateOpen(id) { it.copy(session = s, prPending = s.status != CodeStatus.FINISHED && s.prUrl == null && it.prPending) }
                refreshApprovals(id)
                val ui = openOf(id)?.let { o -> o.approvals[o.pendingFinishKey] }
                if (ui is CodeApprovalUi.Decided && ui.status != "approved") updateOpen(id) { it.copy(prPending = false) }
            }
        }
    }

    /** Called after the unlock (biometric / PIN) for an approve; a deny needs none. */
    fun decide(key: String, approve: Boolean) {
        val o = _state.value.open ?: return
        val ui = o.approvals[key] as? CodeApprovalUi.CanDecide ?: return
        act(o.session.id, "decide") {
            source.decide(o.session.id, key, if (approve) ApprovalDecision.APPROVE else ApprovalDecision.DENY, ui.nonce)
            _notices.tryEmit(if (approve) CodeNotice.Approved else CodeNotice.Denied)
            updateOpen(o.session.id) {
                it.copy(approvals = it.approvals + (key to CodeApprovalUi.Decided(if (approve) "approved" else "denied")),
                    modePending = it.modePending && !(key == CodeApprovals.FULL_AUTO && !approve),
                    hostPending = it.hostPending && !(key == CodeApprovals.HOST_ACCESS && !approve))
            }
            if (key == CodeApprovals.START) pollUntilStarted(o.session.id)
        }
    }

    fun approveForSession(requestId: String) {
        val o = _state.value.open ?: return
        val ui = o.approvals[requestId] as? CodeApprovalUi.CanDecide ?: return
        act(o.session.id, "approve_session") {
            source.decide(o.session.id, requestId, ApprovalDecision.APPROVE, ui.nonce, remember = true)
            _notices.tryEmit(CodeNotice.Approved)
            updateOpen(o.session.id) { it.copy(approvals = it.approvals + (requestId to CodeApprovalUi.Decided("approved"))) }
        }
    }

    fun mergePr() {
        val o = _state.value.open ?: return
        val id = o.session.id
        if (o.session.pr?.mergeReady != true) return
        updateOpen(id) { it.copy(busy = "merge") }
        viewModelScope.launch {
            try {
                source.merge(id)
                refreshSession(id)
                _notices.tryEmit(CodeNotice.MergeRequested)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            } finally {
                updateOpen(id) { it.copy(busy = null) }
            }
        }
    }

    fun extendSession() {
        val o = _state.value.open ?: return
        val id = o.session.id
        updateOpen(id) { it.copy(busy = "extend") }
        viewModelScope.launch {
            try {
                source.extend(id)
                refreshSession(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            } finally {
                updateOpen(id) { it.copy(busy = null) }
            }
        }
    }

    /** Shared with the project ↔ private (SPEC §55.3); the server says who may (`code.manage_forbidden`). */
    fun setVisibility(visibility: String) {
        val o = _state.value.open ?: return
        act(o.session.id, "visibility") {
            val s = source.setVisibility(o.session.id, visibility)
            updateOpen(o.session.id) { it.copy(session = it.session.copy(visibility = s.visibility ?: visibility)) }
        }
    }

    fun delete() {
        val o = _state.value.open ?: return
        act(o.session.id, "delete") {
            source.delete(o.session.id)
            _state.update { it.copy(sessions = it.sessions.filterNot { s -> s.id == o.session.id }) }
            home()
        }
    }

    private fun ensureListening(id: String) {
        if (streamJob?.isActive != true) listen(id)
    }

    private fun act(id: String, name: String, block: suspend () -> Unit) {
        if (openOf(id)?.busy != null) return
        updateOpen(id) { it.copy(busy = name) }
        viewModelScope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(describe(e)))
            } finally {
                updateOpen(id) { it.copy(busy = null) }
            }
        }
    }

    private fun stopListening() {
        streamJob?.cancel(); streamJob = null
        pollJob?.cancel(); pollJob = null
        approvalsJob?.cancel(); approvalsJob = null
    }

    private fun openOf(id: String): OpenSession? = _state.value.open?.takeIf { it.session.id == id }

    private fun updateOpen(id: String, f: (OpenSession) -> OpenSession) =
        _state.update { s -> if (s.open?.session?.id == id) s.copy(open = f(s.open)) else s }

    private fun updateOpenCurrent(f: (OpenSession) -> OpenSession) = _state.update { s -> s.copy(open = s.open?.let(f)) }

    override fun onCleared() {
        stopListening()
    }

    companion object {
        /** How long opening a session may take before the screen says so (and offers «Riprova»). */
        const val OPEN_TIMEOUT_MS = 30_000L
        /** SPEC §495: a mirrored transcript changes only when the person works in the terminal: a slow poll, only while its screen is open. */
        const val CLI_POLL_MS = 10_000L
        const val CLI_MAX_PAGES = 50
        const val CLI_STREAM_FAILURES = 3
    }
}
