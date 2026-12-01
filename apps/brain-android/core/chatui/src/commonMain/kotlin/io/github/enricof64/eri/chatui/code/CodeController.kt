// SPDX-License-Identifier: AGPL-3.0-only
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
    /** SPEC §771: driving the session from here. [CliRemote.view] `OFF` = nothing to show (the viewer stays as it was). */
    val remote: CliRemote = CliRemote(),
)

/** An open request of the machine, with the moment this app received it (the countdown runs on this clock). */
data class CliRequest(val request: io.github.enricof64.eri.shared.history.RemoteRequest, val receivedAt: Long)

/**
 * What the phone knows about driving a QuERI session (SPEC §771): the view, the machine, its state and mode, the requests
 * waiting for an answer, and the fate of the last thing sent. Pure: [apply] takes one stream frame.
 */
data class CliRemote(
    val view: io.github.enricof64.eri.shared.history.RemoteView = io.github.enricof64.eri.shared.history.RemoteView.OFF,
    val machine: io.github.enricof64.eri.shared.history.RemoteMachine? = null,
    /** `running` | `idle` | `waiting` | `offline`. */
    val state: String = "offline",
    val mode: String = "",
    val requests: List<CliRequest> = emptyList(),
    /** `queued` | `delivered` | `accepted` | `done` | `refused` | `expired`, or null. */
    val lastStatus: String? = null,
    /** Something is being sent: the composer waits. */
    val sending: Boolean = false,
) {
    val ready: Boolean get() = view == io.github.enricof64.eri.shared.history.RemoteView.READY
    /** Stop makes sense while the turn runs or waits for an answer. */
    val canStop: Boolean get() = ready && (state == "running" || state == "waiting")

    fun apply(frame: io.github.enricof64.eri.shared.history.RemoteFrame, nowMillis: Long): CliRemote = when (frame) {
        is io.github.enricof64.eri.shared.history.RemoteFrame.State -> copy(state = frame.state, mode = frame.mode.ifEmpty { mode })
        is io.github.enricof64.eri.shared.history.RemoteFrame.Request -> {
            val open = io.github.enricof64.eri.shared.history.CodeRemote.applyRequest(requests.map { it.request }, frame.request)
            copy(requests = open.map { r -> requests.firstOrNull { it.request.id == r.id }?.copy(request = r) ?: CliRequest(r, nowMillis) })
        }
        is io.github.enricof64.eri.shared.history.RemoteFrame.Ack -> copy(lastStatus = frame.status.ifEmpty { lastStatus })
        is io.github.enricof64.eri.shared.history.RemoteFrame.Mirror -> this
    }

    /** Drops the requests whose time ran out on this phone's clock (the machine already counts them as a No). */
    fun expire(nowMillis: Long): CliRemote {
        val keep = requests.filter { io.github.enricof64.eri.shared.history.CodeRemote.answerable(it.request, it.receivedAt, nowMillis) }
        return if (keep.size == requests.size) this else copy(requests = keep)
    }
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


    private val _view = MutableStateFlow<OpenCode?>(null)

    /** The open session, or null on the list. */
    val view: StateFlow<OpenCode?> = _view.asStateFlow()

    /** The id of the open session, or null on the list. */
    val open: StateFlow<String?> get() = _openId
    private val _openId = MutableStateFlow<String?>(null)

    /** The session was not found (deleted or not the person's): the page tells it once. */
    private val _notFound = MutableStateFlow(false)
    val notFound: StateFlow<Boolean> = _notFound.asStateFlow()


    private var loadJob: Job? = null
    private var streamJob: Job? = null
    private var pollJob: Job? = null
    private var approvalsJob: Job? = null
    private var attached = false

    // ── one session ─────────────────────────────────────────────────────────

    /** Opens [id]: its state, its history, then its live stream (while the page is in front). */
    fun openSession(id: String) {
        stopListening()
        loadJob?.cancel()
        _notFound.value = false
        _openId.value = id
        val known = CodeSession(id = id)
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
