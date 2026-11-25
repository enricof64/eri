package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeApprovalUi
import io.github.enricof64.eri.chat.code.CodeApprovals
import io.github.enricof64.eri.chat.code.CodeMode
import io.github.enricof64.eri.chat.code.CodePlans
import io.github.enricof64.eri.chat.code.CodeModelChoice
import io.github.enricof64.eri.chat.code.CodeModelPick
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.DiffFile
import io.github.enricof64.eri.chat.code.DiffParser
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chatui.composer.AttachmentNotice
import io.github.enricof64.eri.chatui.composer.ComposerTools
import io.github.enricof64.eri.chatui.composer.PickKind
import io.github.enricof64.eri.chatui.composer.PickResult
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeCli
import io.github.enricof64.eri.shared.history.CodeCliEvent
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeFinishRequest
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodeSpaceProject
import io.github.enricof64.eri.shared.history.NewProjectForm
import io.github.enricof64.eri.shared.history.NewProjectFormLogic
import io.github.enricof64.eri.shared.history.NewProjectPhase
import io.github.enricof64.eri.shared.history.NewProjectUi
import io.github.enricof64.eri.shared.net.NewProjectRunner
import io.github.enricof64.eri.shared.history.CodePlan
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.CodeFileSource
import io.github.enricof64.eri.shared.history.CodeFiles
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodePlanDocs
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** The sessions list as the page shows it. */
data class CodeListState(
    val sessions: List<CodeSession> = emptyList(),
    val loading: Boolean = false,
    val loaded: Boolean = false,
    val error: Boolean = false,
    val offline: Boolean = false,
    val access: CodeAccess = CodeAccess.UNKNOWN,
)

/** The session that is open: what the server said about it and what its event stream built (Android's `OpenSession`, trimmed). */
data class OpenCode(
    val session: CodeSession,
    val live: CodeLive = CodeLive(),
    val loading: Boolean = true,
    /** It did not load (error or timeout): «Retry», never a spinner forever. */
    val loadFailed: Boolean = false,
    /** The event stream is connected now. */
    val connected: Boolean = false,
    /** key (runner request id, `start`) → what to show for that phone approval. */
    val approvals: Map<String, CodeApprovalUi> = emptyMap(),
    /** The action in flight (`message`, `abort`, `resume`, `decide`), to disable the buttons. */
    val busy: String? = null,
    /** The models Code can use, for the composer's model chip; empty = no chip. */
    val models: List<CodeModelInfo> = emptyList(),
    /** A switch to this paid (API) model waits for the person's confirmation. */
    val paidSwitch: CodeModelInfo? = null,
    val tab: CodeTab = CodeTab.ACTIVITY,
    val diff: DiffState = DiffState(),
    val files: FilesState = FilesState(),
    /** What the server offers for a draft PR / a new repository (`GET /v1/code/capabilities`); null = not read yet. */
    val capabilities: CodeCapabilities? = null,
    /** A PR / publish waits for its approval on the phone (the key is [pendingFinishKey]). */
    val prPending: Boolean = false,
    val pendingFinishKey: String = CodeApprovals.PR,
    /** A switch to Full-auto waits for its approval on the phone. */
    val modePending: Boolean = false,
    /** Server access waits for its approval: its card shows here (key [CodeApprovals.HOST_ACCESS]). */
    val hostPending: Boolean = false,
    /** The plan's Markdown documents (proposal, design, tasks, specs), read only; null = not asked yet. */
    val planDocs: PlanDocsState? = null,
    /** The project has no OpenSpec: the mode [modeConsent] asks before creating `openspec/`. */
    val modeConsent: String? = null,
) {
    /** The live plan (a `plan` event) wins over the session's. */
    val plan: CodePlan? get() = live.plan?.let { CodePlans.merge(session.plan, it) } ?: session.plan

    /** The plan card is shown: Plan mode, or a plan exists. */
    val hasPlan: Boolean get() = codeMode == CodeMode.PLAN || plan?.state != null

    /** A proposed plan waits for the person's review. */
    val canReview: Boolean get() = busy == null && CodePlans.canReview(codeMode, plan)

    /** The mode now: the live event wins over the session's. */
    val codeMode: String get() = CodeMode.of(live.codeMode, session.codeMode, session.sessionMode, session.permissionMode)

    /** The modes this session may switch to. */
    val codeModes: List<String> get() = session.codeModes.filter { it in CodeMode.ALL }.ifEmpty { CodeMode.ALL }

    /** «Keep» / «Discard» / the PR can be asked for: the agent is idle and the session is open. */
    val canFinish: Boolean get() = !active && !closed && status != CodeStatus.PENDING_APPROVAL && session.status != CodeStatus.ERROR

    /** Where a draft PR (`pr`) or a new repository (`publish`) can go. */
    fun targets(action: String): List<CodeCapabilities.Target> = capabilities?.targets(action).orEmpty()

    /** The forge action of this session's mode: `pr` (branch) or `publish` (new project); null = none. */
    val forgeAction: String? get() = when (session.mode) {
        "worktree" -> CodeApprovals.PR
        "new" -> CodeApprovals.PUBLISH
        else -> null
    }

    /** The executor now (base row + reasoning). */
    val currentModel: CodeModelPick get() = CodeModelChoice.current(session, models)

    /** The model chip is usable now: between prompts, nothing in flight. */
    val canChangeModel: Boolean get() = CodeModelChoice.canChange(loading, loadFailed, busy, active, closed, status)

    /** The status to show: the stream's once it has spoken, else the session's. */
    val status: String get() = when {
        session.status in SERVER_ONLY -> session.status
        live.finished != null -> live.status
        live.status.isNotBlank() -> live.status
        else -> session.status
    }

    /** The agent is working (a prompt is in flight). */
    val active: Boolean get() = CodeStatus.isActive(status) || (live.running && !CodeStatus.isClosed(status))
    val closed: Boolean get() = CodeStatus.isClosed(status)

    /** The keys that wait for an answer, in the order they appeared. */
    val pendingKeys: List<String> get() = buildList {
        if (status == CodeStatus.PENDING_APPROVAL) add(CodeApprovals.START)
        live.pending.forEach { add(it.requestId) }
        if (prPending) add(pendingFinishKey)
        if (modePending && codeMode != CodeMode.FULL_AUTO) add(CodeApprovals.FULL_AUTO)
        if (hostPending && session.hostAccess?.state != "on" && session.hostAccess?.state != "always") add(CodeApprovals.HOST_ACCESS)
    }

    /** A message can be written: the session is open and runs (or can). */
    val canSend: Boolean get() = !loading && !loadFailed && !closed && status != CodeStatus.PENDING_APPROVAL

    /** «Resume»: a stopped session (or turn) that can go on. */
    val canResume: Boolean get() {
        if (active || closed) return false
        val last = live.turns.lastOrNull()?.outcome
        return session.resumable || (last != null && last != "ok" && last != CodeReducer.CONTINUED)
    }

    /** A direct session waits for the phone's approval, or was denied: nothing runs, so nothing streams. */
    val streamable: Boolean get() = session.status != CodeStatus.PENDING_APPROVAL && session.status != CodeStatus.DENIED

    private companion object {
        val SERVER_ONLY = setOf(CodeStatus.PENDING_APPROVAL, CodeStatus.DENIED, CodeStatus.FINISHED, CodeStatus.DISCARDED)
    }
}

/**
 * A mirrored terminal session of the `eri` CLI, open read only (SPEC §495): its row and the events read so far.
 * There is nothing to write, approve or advance here; the only action is deleting the mirror.
 */
data class CliView(
    val session: CodeSession,
    val events: List<CodeCliEvent> = emptyList(),
    val loading: Boolean = true,
    /** It did not load (and nothing was read): «Retry». */
    val failed: Boolean = false,
    /** The server's answer to a delete, while it is in flight. */
    val deleting: Boolean = false,
)

/** «Clone»: a fresh clone from a forge connection (SPEC §28), the connection and the repository. */
data class CloneForm(
    val connection: String? = null,
    val owner: String = "",
    val repo: String = "",
    /** A work space's project to clone (its `project_id`); null in the personal space. */
    val workProject: String? = null,
)

/** «New session»: the folders of the server a session can start on, and the forge connections to clone from. */
data class NewCode(
    val projects: List<CodeProject> = emptyList(),
    val loading: Boolean = true,
    val error: Boolean = false,
    val creating: Boolean = false,
    /** The server's reason a start was refused (it names what to fix), or null. */
    val createError: String? = null,
    /** Work spaces only: the session is visible to its author only. */
    val private: Boolean = false,
    /** The forge connections of the catalog (GitHub / Forgejo), to clone from. */
    val connections: List<CodeForgeConnection> = emptyList(),
    /** A work space's code projects (`space_projects`); the ones without a local folder can be cloned. */
    val spaceProjects: List<CodeSpaceProject> = emptyList(),
    /** The clone form is open, or null. */
    val clone: CloneForm? = null,
) {
    /** The catalog is a work space's: sessions belong to a project, a folder that is not a repository cannot start one. */
    val work: Boolean get() = spaceProjects.isNotEmpty() || projects.any { it.projectId != null }

    /** Work projects with no local folder that a connection of the space can clone. */
    val clonable: List<CodeSpaceProject> get() = spaceProjects.filter { it.clone && !it.local }

    /** The clone can start: a known connection, a valid owner and repository, nothing in flight. */
    val canClone: Boolean get() = clone?.let { !creating && CodeRules.cloneValid(it, connections) && (!work || it.workProject != null) } == true
}

/** The plan documents of the open session: loading, what the server sent, or why it could not. */
data class PlanDocsState(
    val loading: Boolean = true,
    val docs: CodePlanDocs? = null,
    val error: String? = null,
)

/** The tabs of an open session. */
enum class CodeTab { ACTIVITY, CHANGES, FILES }

/** The changes of the session against its base. */
data class DiffState(
    val loading: Boolean = false,
    val loaded: Boolean = false,
    val files: List<DiffFile> = emptyList(),
    val truncated: Boolean = false,
    val error: Boolean = false,
)

/** What the file preview shows. */
sealed interface FilePreview {
    val entry: CodeFileEntry
    data class Loading(override val entry: CodeFileEntry) : FilePreview
    data class Text(override val entry: CodeFileEntry, val text: String, val markdown: Boolean) : FilePreview
    data class Image(override val entry: CodeFileEntry, val bytes: ByteArray) : FilePreview
    /** Not shown: [why] is `locked` | `large` | `binary` | `error`. */
    data class Unavailable(override val entry: CodeFileEntry, val why: String) : FilePreview
}

/** The read-only file browser of the session's workspace. */
data class FilesState(
    val path: String = "",
    val entries: List<CodeFileEntry> = emptyList(),
    val truncated: Boolean = false,
    val loading: Boolean = false,
    val loaded: Boolean = false,
    val error: Boolean = false,
    val preview: FilePreview? = null,
)

/** What happened that the page tells in a line (a toast on Android). Never carries a token or a nonce. */
sealed interface CodeNotice {
    data object Approved : CodeNotice
    data object Denied : CodeNotice
    /** The device has no screen lock: the approval cannot be unlocked here. */
    data object NoLock : CodeNotice
    data object UnlockFailed : CodeNotice
    data class Error(val message: String) : CodeNotice
    data object Kept : CodeNotice
    data object Discarded : CodeNotice
    /** A PR / publish was asked for: approve the push on the phone. */
    data object PrRequested : CodeNotice
    data class ModeChanged(val mode: String) : CodeNotice
    data object FullAutoApprovalPending : CodeNotice
    data class FullAutoUnavailable(val reason: String) : CodeNotice
    data object PlanApproved : CodeNotice
    data object PlanRevising : CodeNotice
    data object PlanRejected : CodeNotice
}

/**
 * The state of ERI Code in ERI Chat: the list of sessions and the open session with its live event stream. Plain Kotlin on a
 * scope, so it is tested without a screen and is the same code on Android and iOS (the Android app keeps its own
 * `CodeViewModel`; the rules, [CodeReducer], are shared).
 */
class CodeController(
    private val backend: CodeBackend,
    private val scope: CoroutineScope,
    private val gate: ApprovalGate? = null,
    private val nowMillis: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
) {
    private val _notices = MutableSharedFlow<CodeNotice>(extraBufferCapacity = 8)
    val notices: SharedFlow<CodeNotice> = _notices

    /** The platform's pickers (photos, camera, files) and the reader of what was picked; null = no attachments here. */
    var tools: ComposerTools? = null

    private val _pending = MutableStateFlow<List<PendingAttachment>>(emptyList())

    /** What will go with the next message. */
    val pending: StateFlow<List<PendingAttachment>> = _pending.asStateFlow()

    private val _attachNotices = MutableSharedFlow<AttachmentNotice>(extraBufferCapacity = 4)
    val attachNotices: SharedFlow<AttachmentNotice> = _attachNotices

    /** This device can answer an approval (it has a gate to unlock with). */
    val canApprove: Boolean get() = gate != null

    private val _list = MutableStateFlow(CodeListState())
    val list: StateFlow<CodeListState> = _list.asStateFlow()

    private val _view = MutableStateFlow<OpenCode?>(null)

    /** The open session, or null on the list. */
    val view: StateFlow<OpenCode?> = _view.asStateFlow()

    /** The id of the open session, or null on the list. */
    val open: StateFlow<String?> get() = _openId
    private val _openId = MutableStateFlow<String?>(null)

    /** The session was not found (deleted or not the person's): the page tells it once. */
    private val _notFound = MutableStateFlow(false)
    val notFound: StateFlow<Boolean> = _notFound.asStateFlow()

    private val _cli = MutableStateFlow<CliView?>(null)

    /** The open mirrored terminal session, or null. Always read only. */
    val cli: StateFlow<CliView?> = _cli.asStateFlow()
    private var cliJob: Job? = null
    private var cliAttached = false

    private var loadJob: Job? = null
    private var streamJob: Job? = null
    private var pollJob: Job? = null
    private var approvalsJob: Job? = null
    private var attached = false

    // ── the list ────────────────────────────────────────────────────────────

    fun refresh() {
        _list.update { it.copy(loading = true, error = false, offline = false) }
        scope.launch {
            try {
                val rows = CodeRules.ordered(backend.sessions())
                _list.update { it.copy(sessions = rows, loading = false, loaded = true, access = CodeAccess.OK) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val access = CodeRules.accessOf(e)
                _list.update {
                    it.copy(
                        loading = false, loaded = true, access = access ?: it.access,
                        error = access == null, offline = access == null && e is BrainApiException && e.isNetwork,
                    )
                }
            }
        }
    }

    /** Loads the list the first time the page shows. */
    fun ensureLoaded() { if (!_list.value.loaded && !_list.value.loading) refresh() }

    // ── a new session (SPEC §28.5) ──────────────────────────────────────────

    private val _new = MutableStateFlow<NewCode?>(null)

    /** The «New session» page, or null. */
    val newSession: StateFlow<NewCode?> = _new.asStateFlow()

    fun openNew() {
        _new.value = NewCode()
        loadCatalog()
    }

    private fun loadCatalog() {
        scope.launch {
            try {
                val c = backend.catalog()
                _new.update { it?.copy(projects = c.projects, connections = c.connections, spaceProjects = c.spaceProjects, loading = false, error = false) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _new.update { it?.copy(loading = false, error = true) }
            }
        }
    }

    fun closeNew() { _new.value = null }

    fun setPrivate(on: Boolean) { _new.update { it?.copy(private = on) } }

    /** Starts an EMPTY session on [project] (the environment is made ready; the first message written in it is the task) and opens it. */
    fun startOn(project: CodeProject) {
        val f = _new.value ?: return
        if (f.creating || !CodeRules.canStart(project, f.work)) return
        _new.update { it?.copy(creating = true, createError = null) }
        scope.launch {
            try {
                val s = backend.create(CodeRules.newRequest(project, f.work, f.private))
                _list.update { it.copy(sessions = listOf(s) + it.sessions.filterNot { x -> x.id == s.id }) }
                _new.value = null
                openSession(s.id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _new.update { it?.copy(creating = false, createError = e.message?.takeIf { m -> m.isNotBlank() } ?: "error") }
            }
        }
    }

    // ── clone from a forge (SPEC §28) ──────────────────────────────────────

    /** Opens the clone form; [project] = a work project to clone: its owner and repository come from its primary URL. */
    fun openClone(project: CodeSpaceProject? = null) {
        val f = _new.value ?: return
        val (owner, repo) = CodeRules.ownerRepoOf(project?.primary)
        _new.update { it?.copy(clone = CloneForm(connection = f.connections.singleOrNull()?.id, owner = owner, repo = repo, workProject = project?.id), createError = null) }
    }

    fun editClone(f: (CloneForm) -> CloneForm) { _new.update { n -> n?.copy(clone = n.clone?.let(f)) } }

    fun closeClone() { _new.update { it?.copy(clone = null, createError = null) } }

    /** Clones the repository and opens the EMPTY session on it (the first message written there is the task). */
    fun startClone() {
        val f = _new.value?.takeIf { it.canClone } ?: return
        val form = f.clone ?: return
        _new.update { it?.copy(creating = true, createError = null) }
        scope.launch {
            try {
                val s = backend.create(CodeRules.cloneRequest(form, f.work, f.private))
                _list.update { it.copy(sessions = listOf(s) + it.sessions.filterNot { x -> x.id == s.id }) }
                _new.value = null
                openSession(s.id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _new.update { it?.copy(creating = false, createError = e.message?.takeIf { m -> m.isNotBlank() } ?: "error") }
            }
        }
    }

    // ── a new project (SPEC §112) ───────────────────────────────────────────

    private val _newProject = MutableStateFlow<NewProjectUi?>(null)

    /** The «New project» page, or null. */
    val newProject: StateFlow<NewProjectUi?> = _newProject.asStateFlow()
    private var newProjectJob: Job? = null

    /** How often a pending creation is read again (tests set 0). */
    var newProjectPollMs: Long = 2_000L

    /** «New project»: the page, with the default space and its forge connections loaded (SPEC §126). */
    fun openNewProject() {
        _newProject.value = NewProjectUi()
        scope.launch {
            val default = try { backend.projectsSpace() } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
            val spaces = try { backend.spaces() } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
            val spaceId = default?.id
            val (conns, personal) = loadSpaceConnections(spaceId)
            _newProject.update { np ->
                np?.copy(connections = conns, personalConnections = personal, spaces = spaces,
                    form = np.form.copy(spaceId = spaceId, connectionId = np.form.connectionId ?: conns.firstOrNull()?.id))
            }
        }
    }

    /** The connections of [spaceId] (a work space: its own + linked) and the person's own personal ones. */
    private suspend fun loadSpaceConnections(spaceId: String?): Pair<List<CodeForgeConnection>, List<CodeForgeConnection>> {
        val workId = spaceId?.takeIf { it.startsWith("ws_") }
        val conns = try { backend.connections(workId) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
        val personal = if (workId == null) conns
        else try { backend.connections(null) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
        return conns to personal
    }

    /** «Where»: switching reloads that space's connections and resets the chosen one. */
    fun selectNewProjectSpace(spaceId: String) {
        val np = _newProject.value ?: return
        if (np.form.spaceId == spaceId) return
        _newProject.value = np.copy(form = np.form.copy(spaceId = spaceId, connectionId = null), connectionNotLinked = false)
        scope.launch {
            val (conns, personal) = loadSpaceConnections(spaceId)
            _newProject.update { n ->
                if (n == null || n.form.spaceId != spaceId) n
                else n.copy(connections = conns, personalConnections = personal, form = n.form.copy(connectionId = conns.firstOrNull()?.id))
            }
        }
    }

    fun editNewProject(f: (NewProjectForm) -> NewProjectForm) {
        _newProject.update { it?.copy(form = f(it.form), formError = null) }
    }

    /** Sends the form (or sends it again, «Retry»: the server is idempotent) and follows the creation until it is done. */
    fun submitNewProject() {
        val np = _newProject.value ?: return
        if (np.phase == NewProjectPhase.SUBMITTING || np.phase == NewProjectPhase.RUNNING) return
        NewProjectFormLogic.validate(np.form)?.let { err ->
            _newProject.value = np.copy(formError = err)
            return
        }
        val req = NewProjectFormLogic.toRequest(np.form)
        _newProject.value = np.copy(phase = NewProjectPhase.SUBMITTING, error = null, approval = null, connectionNotLinked = false)
        newProjectJob?.cancel()
        newProjectJob = scope.launch {
            try {
                NewProjectRunner(backend::newProject, backend::newProjectStatus, pollMs = newProjectPollMs)
                    .run(req) { r -> _newProject.update { it?.with(r) } }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (e is BrainApiException && e.code == "code.connection_not_linked") {
                    _newProject.update { it?.copy(phase = NewProjectPhase.FORM, connectionNotLinked = true) }
                } else {
                    _newProject.update { it?.copy(phase = NewProjectPhase.ERROR, error = e.message?.takeIf { m -> m.isNotBlank() } ?: "error") }
                }
            }
        }
    }

    /**
     * «Approve» / «Deny» on the creation's card. Approving needs the device unlock like every approval of ERI Code: without a gate
     * nothing is sent. The polling started by [submitNewProject] follows the outcome.
     */
    fun decideNewProjectApproval(approve: Boolean) {
        val np = _newProject.value ?: return
        val card = np.approval ?: return
        val nonce = card.nonce ?: return
        if (np.deciding) return
        _newProject.value = np.copy(deciding = true)
        scope.launch {
            try {
                if (approve) {
                    val g = gate
                    val ok = g?.unlock(card.title.ifBlank { card.text })
                    if (ok != true) {
                        _newProject.update { it?.copy(deciding = false) }
                        _notices.tryEmit(if (ok == false) CodeNotice.UnlockFailed else CodeNotice.NoLock)
                        return@launch
                    }
                }
                backend.decideApproval(card.id, if (approve) ApprovalDecision.APPROVE else ApprovalDecision.DENY, nonce)
                _newProject.update { n -> n?.copy(deciding = false, approval = n.approval?.copy(status = if (approve) "approved" else "denied")) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _newProject.update { it?.copy(deciding = false, error = e.message?.takeIf { m -> m.isNotBlank() } ?: "error") }
            }
        }
    }

    /** «Open session» on the done card: close the page and follow the session it created. */
    fun openCreatedSession() {
        val sid = _newProject.value?.result?.sessionId ?: return
        newProjectJob?.cancel()
        newProjectJob = null
        _newProject.value = null
        _new.value = null
        openSession(sid)
    }

    /** Back from «New project» to «New session» (its folders are read again: the new one is there). */
    fun closeNewProject() {
        newProjectJob?.cancel()
        newProjectJob = null
        _newProject.value = null
        if (_new.value != null) loadCatalog()
        refresh()
    }

    // ── one session ─────────────────────────────────────────────────────────

    // ── a terminal session of the `eri` CLI, mirrored read only (SPEC §495) ─────

    /** Opens the mirrored session [id] and reads its transcript page by page. */
    fun openCli(id: String) {
        stopListening()
        loadJob?.cancel()
        cliJob?.cancel()
        _notFound.value = false
        _openId.value = null
        _view.value = null
        _cli.value = CliView(_list.value.sessions.firstOrNull { it.id == id } ?: CodeSession(id = id, origin = CodeCli.ORIGIN, readOnly = true))
        cliJob = scope.launch { readCli(id, first = true) }
    }

    fun retryCli() { _cli.value?.let { openCli(it.session.id) } }

    /** Back to the list. */
    fun closeCli() {
        cliJob?.cancel()
        cliJob = null
        _cli.value = null
        refresh()
    }

    /** The page is in front: look for new events every [CLI_POLL_MS]. Nothing runs in the background. */
    fun attachCli() {
        cliAttached = true
        val id = _cli.value?.session?.id ?: return
        if (cliJob?.isActive == true) return
        cliJob = scope.launch { readCli(id, first = false); pollCli(id) }
    }

    fun detachCli() {
        cliAttached = false
        cliJob?.cancel()
        cliJob = null
    }

    private suspend fun pollCli(id: String) {
        while (currentCoroutineContext().isActive) {
            delay(CLI_POLL_MS)
            readCli(id, first = false)
        }
    }

    /** Reads every page after the last seq seen (at most [CLI_MAX_PAGES] in one go). */
    private suspend fun readCli(id: String, first: Boolean) {
        try {
            var pages = 0
            while (pages++ < CLI_MAX_PAGES) {
                val from = _cli.value?.takeIf { it.session.id == id }?.events?.let(CodeCli::cursor) ?: return
                val page = backend.cliEvents(id, from, CodeCli.PAGE_LIMIT).results
                _cli.update { v -> if (v != null && v.session.id == id) v.copy(events = CodeCli.merge(v.events, page), loading = false, failed = false) else v }
                if (!CodeCli.hasMore(page)) break
            }
            _cli.update { v -> if (v != null && v.session.id == id) v.copy(loading = false) else v }
            if (first && cliAttached && cliJob?.isActive == true) pollCli(id)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (e is BrainApiException && e.status == 404) {
                _notFound.value = true
                _cli.value = null
                refresh()
            } else _cli.update { v -> if (v != null && v.session.id == id) v.copy(loading = false, failed = v.events.isEmpty()) else v }
        }
    }

    /** Deletes the mirror on the server (the terminal's own copy stays); the caller asks for the confirmation first. */
    fun deleteCli() {
        val v = _cli.value ?: return
        if (v.deleting) return
        _cli.value = v.copy(deleting = true)
        scope.launch {
            try {
                backend.deleteCli(v.session.id)
                cliJob?.cancel()
                cliJob = null
                _cli.value = null
                _list.update { st -> st.copy(sessions = st.sessions.filterNot { it.id == v.session.id }) }
                refresh()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _cli.update { it?.copy(deleting = false) }
                _notices.tryEmit(CodeNotice.Error(e.message?.takeIf { m -> m.isNotBlank() } ?: "error"))
            }
        }
    }

    /** Opens [id]: its state, its history, then its live stream (while the page is in front). */
    fun openSession(id: String) {
        if (id.startsWith(CodeCli.ID_PREFIX)) { openCli(id); return }
        cliJob?.cancel()
        _cli.value = null
        stopListening()
        loadJob?.cancel()
        _notFound.value = false
        _openId.value = id
        val known = _list.value.sessions.firstOrNull { it.id == id } ?: CodeSession(id = id)
        clearPending()
        _view.value = OpenCode(known)
        loadModels(id)
        loadJob = scope.launch { load(id) }
    }

    fun retry() { _openId.value?.let(::openSession) }

    private suspend fun load(id: String) {
        try {
            withTimeout(OPEN_TIMEOUT_MS) {
                val s = backend.session(id)
                // server access asked earlier and not decided yet: its card again
                update(id) { it.copy(session = s, hostPending = CodeApprovals.HOST_ACCESS in s.approvals) }
                // a direct session waits for the phone: nothing runs (and streams) until it is approved
                if (s.status != CodeStatus.PENDING_APPROVAL && s.status != CodeStatus.DENIED) {
                    val snap = backend.snapshot(id, 0)
                    update(id) { it.copy(live = CodeReducer.applyAll(it.live, snap.events), loading = false, loadFailed = false) }
                } else update(id) { it.copy(loading = false, loadFailed = false) }
            }
            refreshApprovals(id)
            loadCapabilities(id)
            val o = _view.value
            if (o != null && o.session.id == id) {
                if (!o.streamable) { if (attached) pollUntilStarted(id) } else if (attached) listen(id)
            }
        } catch (e: TimeoutCancellationException) {
            update(id) { it.copy(loading = false, loadFailed = true) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (e is BrainApiException && e.status == 404) {
                _notFound.value = true
                _openId.value = null
                _view.value = null
                refresh()
            } else update(id) { it.copy(loading = false, loadFailed = true) }
        }
    }

    /** Back to the list: the session goes on on the server, this device stops following it. */
    fun closeSession() {
        stopListening()
        loadJob?.cancel()
        clearPending()
        _openId.value = null
        _view.value = null
        refresh()
    }

    /** The session page is in front and the app is in the foreground: follow the stream. */
    fun attach() {
        attached = true
        val id = _openId.value ?: return
        val o = _view.value ?: return
        if (o.loading || o.loadFailed) return
        if (!o.streamable) { pollUntilStarted(id); return }
        if (streamJob?.isActive != true) {
            scope.launch { refreshSession(id) }
            listen(id)
        }
    }

    /**
     * The page left the screen or the app went to the background: close the stream. With `view=1` the server shows this
     * session's approvals on screen instead of pushing them, so a stream left open would hide the push.
     */
    fun detach() {
        attached = false
        stopListening()
    }

    /** A direct session waits for the phone: look again every few seconds, and follow it once it runs. */
    private fun pollUntilStarted(id: String) {
        pollJob?.cancel()
        pollJob = scope.launch {
            while (isActive) {
                delay(POLL_MS)
                val s = runCatching { backend.session(id) }.getOrNull() ?: continue
                update(id) { it.copy(session = s) }
                refreshApprovals(id)
                if (s.status == CodeStatus.PENDING_APPROVAL) continue
                if (s.status != CodeStatus.DENIED && s.status != CodeStatus.ERROR) {
                    val snap = runCatching { backend.snapshot(id, 0) }.getOrNull()
                    if (snap != null) update(id) { it.copy(live = CodeReducer.applyAll(CodeLive(), snap.events)) }
                    if (attached) listen(id)
                }
                return@launch
            }
        }
    }

    private fun stopListening() {
        pollJob?.cancel()
        pollJob = null
        approvalsJob?.cancel()
        approvalsJob = null
        streamJob?.cancel()
        streamJob = null
        _view.value?.let { v -> _view.value = v.copy(connected = false) }
    }

    /** Follows the event stream from the last seq seen; reconnects with a back-off (1 s, doubling to 15 s). */
    private fun listen(id: String) {
        streamJob?.cancel()
        streamJob = scope.launch {
            var backoff = 1_000L
            while (isActive) {
                try {
                    val from = _view.value?.takeIf { _openId.value == id }?.live?.seq ?: return@launch
                    backend.events(id, from).collect { ev ->
                        backoff = 1_000L
                        update(id) { it.copy(connected = true) }
                        if (ev != null) onEvent(id, ev)
                    }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    if (e is BrainApiException && e.status == 404) return@launch
                }
                update(id) { it.copy(connected = false) }
                delay(backoff)
                backoff = (backoff * 2).coerceAtMost(MAX_BACKOFF_MS)
            }
        }
    }

    private fun onEvent(id: String, ev: JsonObject) {
        update(id) { it.copy(live = CodeReducer.apply(it.live, ev)) }
        when ((ev["type"] as? JsonPrimitive)?.contentOrNull) {
            "approval_pending", "approval_resolved" -> refreshApprovals(id)
            // the session's own fields (status, branch, PR, model, mode) changed: read them again
            "done" -> { scope.launch { refreshSession(id) }; if (_view.value?.diff?.loaded == true) loadDiff() }
            "finished" -> { update(id) { it.copy(prPending = false) }; scope.launch { refreshSession(id) } }
            "mode", "model", "pr_status", "merged", "extended", "host_access", "net_access" ->
                scope.launch { refreshSession(id) }
            // the plan changed: its documents too, once they were asked for
            "plan" -> if (_view.value?.takeIf { it.session.id == id }?.planDocs != null) loadPlanDocs()
        }
    }

    /** Links each pending key to its phone request and asks whether THIS device may answer it (the server links it a moment after the event). */
    private fun refreshApprovals(id: String) {
        approvalsJob?.cancel()
        approvalsJob = scope.launch {
            repeat(12) { attempt ->
                val o = _view.value?.takeIf { it.session.id == id } ?: return@launch
                val keys = o.pendingKeys
                if (keys.isEmpty()) { update(id) { it.copy(approvals = emptyMap()) }; return@launch }
                var map = o.session.approvals
                if (keys.any { it !in map }) {
                    runCatching { backend.session(id) }.getOrNull()?.let { s -> update(id) { it.copy(session = s) }; map = s.approvals }
                }
                val out = keys.associateWith { k ->
                    val aid = map[k]
                    if (aid == null) CodeApprovalUi.Preparing
                    else try {
                        CodeApprovals.state(aid, backend.approval(aid), forbidden = false, nowMillis = nowMillis())
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        CodeApprovals.state(aid, null, forbidden = true, nowMillis = nowMillis())
                    }
                }
                // a decided server access leaves no card: the session says the outcome
                val hostDone = out[CodeApprovals.HOST_ACCESS] is CodeApprovalUi.Decided
                update(id) { it.copy(approvals = out.filterKeys { k -> !(k == CodeApprovals.HOST_ACCESS && hostDone) }, hostPending = it.hostPending && !hostDone) }
                if (out.values.none { it is CodeApprovalUi.Preparing }) return@launch
                delay(if (attempt < 4) 500L else 1_500L)
            }
        }
    }

    // ── changes and files, read-only (SPEC §147) ────────────────────────────

    fun selectTab(tab: CodeTab) {
        val o = _view.value ?: return
        _view.update { it?.copy(tab = tab) }
        if (tab == CodeTab.CHANGES) loadDiff()
        if (tab == CodeTab.FILES && !o.files.loaded) browse("")
    }

    fun loadDiff() {
        val id = _openId.value ?: return
        update(id) { it.copy(diff = it.diff.copy(loading = true, error = false)) }
        scope.launch {
            try {
                val d = backend.diff(id)
                val files = DiffParser.parse(d.diff)
                update(id) { it.copy(diff = DiffState(loaded = true, files = files, truncated = d.truncated)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                update(id) { it.copy(diff = it.diff.copy(loading = false, loaded = true, error = true)) }
            }
        }
    }

    private fun source(o: OpenCode): CodeFileSource =
        CodeFiles.session(o.session.id, o.session.spaceId) ?: CodeFileSource(CodeFileSource.Kind.SESSION, o.session.id)

    fun browse(path: String) {
        val o = _view.value ?: return
        val id = o.session.id
        update(id) { it.copy(files = it.files.copy(loading = true, error = false, preview = null)) }
        scope.launch {
            try {
                val l = backend.files(source(o), path)
                update(id) { it.copy(files = FilesState(path = l.path.ifEmpty { path }, entries = CodeFiles.sorted(l.entries), truncated = l.truncated, loaded = true)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                update(id) { it.copy(files = it.files.copy(loading = false, loaded = true, error = true)) }
            }
        }
    }

    fun up() { _view.value?.files?.path?.let { browse(CodeFiles.parent(it)) } }

    /** A tap on a row: a folder opens, a file previews (never downloads: this browser is read-only). */
    fun open(e: CodeFileEntry) {
        if (e.isDir) { browse(e.path); return }
        val o = _view.value ?: return
        val id = o.session.id
        val kind = CodeFiles.preview(e)
        fun show(p: FilePreview) = update(id) { it.copy(files = it.files.copy(preview = p)) }
        when (kind) {
            CodeFiles.Preview.NONE -> return
            CodeFiles.Preview.LOCKED -> show(FilePreview.Unavailable(e, "locked"))
            CodeFiles.Preview.LARGE -> show(FilePreview.Unavailable(e, "large"))
            else -> {
                show(FilePreview.Loading(e))
                scope.launch {
                    try {
                        val b = backend.filePreview(source(o), e.path)
                        show(when (kind) {
                            CodeFiles.Preview.IMAGE -> FilePreview.Image(e, b)
                            else -> FilePreview.Text(e, b.decodeToString(), markdown = kind == CodeFiles.Preview.MARKDOWN)
                        })
                    } catch (x: CancellationException) {
                        throw x
                    } catch (x: Exception) {
                        show(FilePreview.Unavailable(e, if (x is BrainApiException && x.status == 415) "binary" else if (x is BrainApiException && x.status == 413) "large" else "error"))
                    }
                }
            }
        }
    }

    fun closePreview() { _view.update { it?.copy(files = it.files.copy(preview = null)) } }

    // ── attachments (SPEC §25.18) ───────────────────────────────────────────

    /** Opens the platform picker; what it returns is added up to the limits of [AttachmentRules]. */
    fun pick(kind: PickKind) {
        val t = tools ?: return
        val room = AttachmentRules.MAX_FILES - _pending.value.size
        if (room <= 0) { _attachNotices.tryEmit(AttachmentNotice.TOO_MANY); return }
        val done: (PickResult) -> Unit = { r ->
            when (r) {
                is PickResult.Picked -> {
                    val added = AttachmentRules.add(_pending.value, r.items)
                    _pending.value = added.list
                    if (AttachmentRules.Issue.TOO_MANY in added.issues) _attachNotices.tryEmit(AttachmentNotice.TOO_MANY)
                    if (AttachmentRules.Issue.TOO_BIG in added.issues) _attachNotices.tryEmit(AttachmentNotice.TOO_BIG)
                    t.release(r.items.filter { it !in added.list })
                }
                PickResult.CameraDenied -> _attachNotices.tryEmit(AttachmentNotice.CAMERA_DENIED)
                PickResult.Failed -> _attachNotices.tryEmit(AttachmentNotice.FAILED)
                PickResult.Cancelled -> Unit
            }
        }
        when (kind) {
            PickKind.PHOTOS -> t.pickPhotos(room, done)
            PickKind.CAMERA -> t.takePhoto(done)
            PickKind.FILES -> t.pickFiles(room, done)
        }
    }

    fun removeAttachment(id: String) {
        val gone = _pending.value.filter { it.id == id }
        _pending.value = _pending.value.filterNot { it.id == id }
        tools?.release(gone)
    }

    private fun clearPending() {
        tools?.release(_pending.value)
        _pending.value = emptyList()
    }

    // ── the model (SPEC §125) ───────────────────────────────────────────────

    private fun loadModels(id: String) {
        scope.launch {
            val rows = runCatching { backend.models() }.getOrNull() ?: return@launch   // no list: no chip, nothing else changes
            update(id) { it.copy(models = rows) }
        }
    }

    /** Another model for the session (between prompts); a paid (API) one asks the confirmation first. */
    fun changeModel(modelId: String, confirmed: Boolean = false) {
        val o = _view.value ?: return
        if (!o.canChangeModel || modelId == o.currentModel.model) return
        val m = o.models.firstOrNull { it.id == modelId } ?: return
        if (!m.available) return
        if (m.paid && !confirmed) { update(o.session.id) { it.copy(paidSwitch = m) }; return }
        postModel(o.session.id, modelId, CodeModelChoice.start(m))
    }

    fun confirmPaidSwitch() {
        val m = _view.value?.paidSwitch ?: return
        _view.update { it?.copy(paidSwitch = null) }
        changeModel(m.id, confirmed = true)
    }

    fun cancelPaidSwitch() { _view.update { it?.copy(paidSwitch = null) } }

    /** Another reasoning option for the same model. */
    fun changeReasoning(option: String) {
        val o = _view.value ?: return
        if (!o.canChangeModel || option == o.currentModel.reasoning) return
        if (option !in CodeModelChoice.options(o.models, o.currentModel.model)) return
        postModel(o.session.id, null, option)
    }

    private fun postModel(id: String, model: String?, reasoning: String?) = act(id, "model") {
        // 409 (working / closed), 422 `code.model`, 402 `code.budget_exceeded`: the error shows, nothing changes
        val s = backend.setModel(id, model, reasoning)
        update(id) { it.copy(session = it.session.copy(model = s.model ?: it.session.model, plannerModel = s.plannerModel ?: it.session.plannerModel,
            modelInfo = s.modelInfo ?: it.session.modelInfo, plannerModelInfo = s.plannerModelInfo ?: it.session.plannerModelInfo)) }
        refreshSession(id)
    }

    // ── actions ─────────────────────────────────────────────────────────────

    /** Runs [block] as the one action in flight of the open session; a failure becomes a notice. */
    private fun act(id: String, name: String, block: suspend () -> Unit) {
        if (_view.value?.takeIf { it.session.id == id }?.busy != null) return
        update(id) { it.copy(busy = name) }
        scope.launch {
            try {
                block()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _notices.tryEmit(CodeNotice.Error(e.message?.takeIf { it.isNotBlank() } ?: "error"))
            } finally {
                update(id) { it.copy(busy = null) }
            }
        }
    }

    /** Sends [text] into the open session; while the agent works it is queued as a follow-up. False = nothing to send. */
    fun send(text: String): Boolean {
        val o = _view.value?.takeIf { it.canSend } ?: return false
        val t = text.trim()
        val files = _pending.value
        if (t.isEmpty() && files.isEmpty()) return false
        // a files-only message (SPEC §25.18): the server needs a text
        val body = t.ifEmpty { "(attachments)" }
        if (o.session.awaitingFirstMessage) {
            // the first message is the task (SPEC §28.5): it also titles the session
            val title = body.lineSequence().first().take(80)
            update(o.session.id) { it.copy(session = it.session.copy(awaitingFirstMessage = false, title = title)) }
        }
        val id = o.session.id
        val reader = tools
        act(id, "message") {
            val names = files.map { it.name }
            if (files.isNotEmpty()) {
                val r = reader ?: throw IllegalStateException("no attachments here")
                files.forEach { f -> backend.uploadFile(id, f.name, r.read(f).bytes) }
            }
            backend.message(id, body, if (o.active) "follow_up" else "prompt", names)
            if (files.isNotEmpty()) clearPending()
            if (streamJob?.isActive != true && attached) listen(id)
        }
        return true
    }

    fun abort() {
        val id = _openId.value ?: return
        act(id, "abort") { backend.abort(id) }
    }

    fun resume() {
        val id = _openId.value ?: return
        act(id, "resume") { backend.resume(id); if (streamJob?.isActive != true && attached) listen(id) }
    }

    /** «Approve» after the unlock (its prompt says [reason], localised by the page); «Deny» needs none. [remember] = approve for the rest of the session. */
    fun decide(key: String, approve: Boolean, remember: Boolean = false, reason: String? = null) {
        val o = _view.value ?: return
        val ui = o.approvals[key] as? CodeApprovalUi.CanDecide ?: return
        val id = o.session.id
        act(id, "decide") {
            if (approve) {
                val g = gate
                if (g == null) { _notices.tryEmit(CodeNotice.NoLock); return@act }
                when (g.unlock(reason ?: ui.text)) {
                    true -> Unit
                    false -> { _notices.tryEmit(CodeNotice.UnlockFailed); return@act }
                    null -> { _notices.tryEmit(CodeNotice.NoLock); return@act }
                }
            }
            backend.decide(id, key, if (approve) ApprovalDecision.APPROVE else ApprovalDecision.DENY, ui.nonce, remember && approve)
            _notices.tryEmit(if (approve) CodeNotice.Approved else CodeNotice.Denied)
            update(id) { it.copy(approvals = it.approvals + (key to CodeApprovalUi.Decided(if (approve) "approved" else "denied")),
                modePending = it.modePending && !(key == CodeApprovals.FULL_AUTO && !approve),
                hostPending = it.hostPending && !(key == CodeApprovals.HOST_ACCESS && !approve)) }
            if (key == CodeApprovals.START) pollUntilStarted(id)
        }
    }

    // ── the plan's documents and «Revoke internet» (SPEC §25.16, §138.2) ──

    /** The plan and its Markdown documents; 404 `code.plan_none` = no plan yet (not an error). Read only. */
    fun loadPlanDocs() {
        val o = _view.value ?: return
        val id = o.session.id
        update(id) { it.copy(planDocs = (it.planDocs ?: PlanDocsState()).copy(loading = true, error = null)) }
        scope.launch {
            try {
                val r = backend.plan(id)
                update(id) { cur ->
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
                update(id) { it.copy(planDocs = PlanDocsState(false, null, if (none) null else e.message?.takeIf { m -> m.isNotBlank() } ?: "error")) }
            }
        }
    }

    /** «Revoke internet»: no approval, it only takes power away. The session is read again, so its access line follows. */
    fun revokeNet() {
        val id = _view.value?.session?.id ?: return
        act(id, "net_access") { backend.revokeNet(id); refreshSession(id) }
    }

    private fun loadCapabilities(id: String) {
        scope.launch {
            val caps = runCatching { backend.capabilities() }.getOrNull() ?: CodeCapabilities()
            update(id) { it.copy(capabilities = caps) }
        }
    }

    /** `keep` (commit on the branch), `discard`, `pr` (push + draft PR) or `publish` (new repository): the last two wait for the phone's approval. */
    fun finish(action: String, connectionId: String? = null) {
        val o = _view.value ?: return
        val id = o.session.id
        act(id, action) {
            val publish = action == CodeApprovals.PUBLISH
            val r = backend.finish(id, CodeFinishRequest(action, connectionId = connectionId,
                repoName = if (publish) o.session.path else null, private = if (publish) true else null))
            if (r.status == "approval_pending") {
                update(id) { it.copy(prPending = true, pendingFinishKey = action) }
                _notices.tryEmit(CodeNotice.PrRequested)
                refreshSession(id)
                refreshApprovals(id)
                pollPr(id)
            } else {
                _notices.tryEmit(if (action == "discard") CodeNotice.Discarded else CodeNotice.Kept)
                refreshSession(id)
            }
        }
    }

    /** Until the PR / publish is decided (or done): the session says so. */
    private fun pollPr(id: String) {
        pollJob?.cancel()
        pollJob = scope.launch {
            while (isActive && _view.value?.takeIf { it.session.id == id }?.prPending == true) {
                delay(POLL_MS)
                val s = runCatching { backend.session(id) }.getOrNull() ?: continue
                update(id) { it.copy(session = s, prPending = s.status != CodeStatus.FINISHED && s.prUrl == null && it.prPending) }
                refreshApprovals(id)
                val ui = _view.value?.takeIf { it.session.id == id }?.let { o -> o.approvals[o.pendingFinishKey] }
                if (ui is CodeApprovalUi.Decided && ui.status != "approved") update(id) { it.copy(prPending = false) }
            }
        }
    }

    /**
     * Switches to [target] (Classic, Plan, Semi-auto, Full-auto). A project without OpenSpec answers 422 `code.openspec_consent`
     * and [OpenCode.modeConsent] asks; Full-auto never switches at once: it waits for the phone's approval.
     */
    fun changeMode(target: String, openspecInit: Boolean = false, confirmed: Boolean = false) {
        val o = _view.value ?: return
        if (target == o.codeMode) return
        val id = o.session.id
        if (o.busy != null) return
        update(id) { it.copy(busy = "mode", modeConsent = null) }
        scope.launch {
            try {
                val r = backend.setCodeMode(id, target, openspecInit = if (openspecInit) true else null, confirmed = if (confirmed) true else null)
                if (r.status == "approval_pending") {
                    update(id) {
                        it.copy(modePending = true, session = r.approvalId?.let { aid -> it.session.copy(approvals = it.session.approvals + (CodeApprovals.FULL_AUTO to aid)) } ?: it.session)
                    }
                    _notices.tryEmit(CodeNotice.FullAutoApprovalPending)
                    refreshApprovals(id)
                    refreshSession(id)
                } else {
                    update(id) {
                        it.copy(session = it.session.copy(codeMode = r.codeMode ?: target, codeModes = r.codeModes.ifEmpty { it.session.codeModes }),
                            live = it.live.copy(codeMode = r.codeMode ?: target))
                    }
                    _notices.tryEmit(CodeNotice.ModeChanged(target))
                    refreshSession(id)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (e is BrainApiException && e.code == "code.openspec_consent" && !openspecInit) update(id) { it.copy(modeConsent = target) }
                else if (e is BrainApiException && e.code == "code.mode_full_auto") _notices.tryEmit(CodeNotice.FullAutoUnavailable(e.message ?: ""))
                else _notices.tryEmit(CodeNotice.Error(e.message?.takeIf { it.isNotBlank() } ?: "error"))
            } finally {
                update(id) { it.copy(busy = null) }
            }
        }
    }

    /** `approve` | `revise` (feedback required) | `reject` the proposed plan. */
    fun reviewPlan(action: String, feedback: String = "") {
        val o = _view.value ?: return
        val body = CodePlans.review(action, feedback) ?: return
        if (!o.canReview) return
        val id = o.session.id
        act(id, "review") {
            val r = backend.reviewPlan(id, body.action, body.feedback)
            (r["plan"] as? JsonObject)?.let { p ->
                runCatching { BrainJson.decodeFromJsonElement(CodePlan.serializer(), p) }.getOrNull()
            }?.let { p -> update(id) { it.copy(live = it.live.copy(plan = CodePlans.merge(it.live.plan ?: it.session.plan, p))) } }
            _notices.tryEmit(when (body.action) {
                "approve" -> CodeNotice.PlanApproved
                "revise" -> CodeNotice.PlanRevising
                else -> CodeNotice.PlanRejected
            })
            if (body.action != "reject" && streamJob?.isActive != true && attached) listen(id)
            refreshSession(id)
        }
    }

    fun confirmModeConsent() {
        val t = _view.value?.modeConsent ?: return
        changeMode(t, openspecInit = true, confirmed = true)
    }

    fun cancelModeConsent() { _view.update { it?.copy(modeConsent = null) } }

    private suspend fun refreshSession(id: String) {
        val s = runCatching { backend.session(id) }.getOrNull() ?: return
        update(id) { it.copy(session = s) }
        _list.update { st -> st.copy(sessions = st.sessions.map { x -> if (x.id == id) s else x }) }
    }

    private fun update(id: String, f: (OpenCode) -> OpenCode) {
        _view.update { v -> if (v != null && v.session.id == id) f(v) else v }
    }

    suspend fun session(id: String): CodeSession = backend.session(id)

    companion object {
        /** A runner that does not answer must not leave the screen on its spinner. */
        const val OPEN_TIMEOUT_MS = 20_000L
        const val MAX_BACKOFF_MS = 15_000L
        const val POLL_MS = 3_000L
        /** A mirrored transcript changes only when the person works in the terminal: a slow poll, only while the page is open. */
        const val CLI_POLL_MS = 10_000L
        const val CLI_MAX_PAGES = 50
    }
}
