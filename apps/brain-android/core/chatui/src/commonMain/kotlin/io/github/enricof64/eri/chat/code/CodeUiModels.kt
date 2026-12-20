// SPDX-License-Identifier: MPL-2.0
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

/**
 * What the shared model picker needs besides the model rows (the ONE catalog, `GET /v1/models/registry`): what the `code` surface
 * does with it, the person's pinned cloud models (the same as ERI Chat's) and whether the list is a work space's.
 */
data class CodePickerState(
    val surface: io.github.enricof64.eri.shared.history.PickerSurface = io.github.enricof64.eri.shared.history.PickerSurface.CODE,
    val pins: List<String>? = null,
    val spaceScoped: Boolean = false,
)

data class CodeUiState(
    val picker: CodePickerState = CodePickerState(),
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
