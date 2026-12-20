// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.JsonTransformingSerializer
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * ERI Code (SPEC §25): the wire format of `/v1/code/…` for the chat app's
 * «Code» section. Owner only: any other profile gets 403 `code.forbidden`.
 *
 * Session status (brain-assist): `starting` · `queued` · `running` ·
 * `waiting_approval` · `idle` · `pending_approval` (direct mode, waiting for the
 * phone) · `denied` · `error` · `finished` · `discarded`.
 */
/** SPEC §779: `{enabled, state: idle|running|paused|done, done, total}`; the whole board is `GET …/board`. */
@Serializable
data class CodeBoardLine(val enabled: Boolean = false, val state: String = "idle", val done: Int = 0, val total: Int = 0)

@Serializable
data class CodeSession(
    val id: String,
    @SerialName("conversation_id") val conversationId: String? = null,
    /** `worktree` | `new` | `direct`. */
    val mode: String = "worktree",
    val path: String? = null,
    val title: String? = null,
    val model: String? = null,
    @SerialName("planner_model") val plannerModel: String? = null,
    /** SPEC §125: the executor named for display (null = older server: show [model]). */
    @SerialName("model_info") val modelInfo: CodeModelRef? = null,
    /** SPEC §125: the planner named for display (null = no planner, or an older server). */
    @SerialName("planner_model_info") val plannerModelInfo: CodeModelRef? = null,
    val status: String = "",
    val created: Double = 0.0,
    val updated: Double = 0.0,
    @SerialName("pr_url") val prUrl: String? = null,
    val branch: String? = null,
    @SerialName("deep_link") val deepLink: String? = null,
    /** Runner request id (or `start` / `pr`) → phone approval id (`/v1/app/approvals/{id}`). */
    val approvals: Map<String, String> = emptyMap(),
    // live fields (from the runner, on GET /v1/code/sessions/{id})
    val base: String? = null,
    val usage: CodeUsage? = null,
    @SerialName("last_text") val lastText: String? = null,
    @SerialName("last_outcome") val lastOutcome: String? = null,
    @SerialName("pending_approvals") val pendingApprovals: List<CodePendingApproval> = emptyList(),
    val seq: Int? = null,
    /**
     * The last failure: `{code, message}` (P3) or a plain string (older servers).
     * Read it through [lastError].
     */
    @SerialName("error") val errorRaw: JsonElement? = null,
    val commit: String? = null,
    val runs: Int? = null,
    val repo: String? = null,
    /** The check command of the session ("Run the check"), null = none. */
    val check: String? = null,
    /** Only in the answer of a create in direct mode: the phone approval to wait for. */
    @SerialName("approval_id") val approvalId: String? = null,
    // P3 (all optional: an older server sends none of them)
    /** Only while `queued`: position and how many are queued. */
    val queue: CodeQueue? = null,
    val budget: CodeBudget? = null,
    /** Only when a paid model was used. */
    val cost: CodeCost? = null,
    /** The executor or the planner is a paid API model. */
    val paid: Boolean = false,
    /** SPEC §193: the advisor, an API model the agent may consult for a second opinion; null = an older server. */
    val advisor: CodeAdvisor? = null,
    /** SPEC §779: the session board's compact line; null while the board is off (older server, or `CODE_BOARD` unset). */
    val board: CodeBoardLine? = null,
    /** The last run was interrupted or failed: «Resume» (`POST …/resume`) makes sense. */
    val resumable: Boolean = false,
    /** The worktree was archived by the stale-worktree cleanup; the next message restores it. */
    val parked: Boolean = false,
    /** End-of-session summary (also written to the coding journal). */
    val summary: String? = null,
    /** The project context given to the agent at start. */
    val memory: CodeMemory? = null,
    /** PR status of the session branch (last known, cached). */
    val pr: CodePr? = null,
    // session modes (SPEC §25.16; an older server sends none of them)
    // new unified execution mode (SPEC §25; supersedes session_mode + permission_mode)
    /** `classic` | `plan` | `semi_auto` | `full_auto`. */
    @SerialName("code_mode") val codeMode: String? = null,
    /** The modes this session may switch to. */
    @SerialName("code_modes") val codeModes: List<String> = emptyList(),
    /** Plan mode only: run tasks one by one instead of all at once. */
    @SerialName("plan_tasks") val planTasks: Boolean = false,
    // legacy session/permission modes (for clients that need them; new clients should use code_mode)
    /** `classic` | `plan` | `task` | `auto` (workflow only, never auto for new code_mode). */
    @SerialName("session_mode") val sessionMode: String = "classic",
    /** The plan's state, in the list rows (the full [plan] is on GET of one session). */
    @SerialName("plan_state") val planState: String? = null,
    /** Plan / Task mode only: the OpenSpec change and its tasks. */
    val plan: CodePlan? = null,
    /** Auto mode only (legacy) or Semi-auto/Full-auto mode: the hard caps and what was used of them. */
    val auto: CodeAuto? = null,
    // legacy permission modes (SPEC §25.17; older clients use these)
    /** `ask` | `auto` | `plan` | `bypass`; null = Ask (Auto for an older `session_mode: auto`). */
    @SerialName("permission_mode") val permissionMode: String? = null,
    /** The modes this session may switch to (legacy; use codeModes for new code_mode). */
    @SerialName("permission_modes") val permissionModes: List<String> = emptyList(),
    /** The session has the server tools: writes on the server always ask, in every mode. */
    @SerialName("host_tools") val hostTools: Boolean = false,
    /** Server access approval state (SPEC §27.9). */
    @SerialName("host_access") val hostAccess: CodeHostAccess? = null,
    /** The runner's full-access regime (internet, GitHub, MCP, gated by approval; SPEC §83, §90.3 banner). */
    @SerialName("full_access") val fullAccess: Boolean = false,
    /**
     * Internet after a private read (SPEC §138): `open` | `guarded` (every outbound request asks) |
     * `on` (allowed for the session, with who/when); null outside full access or on an older server.
     */
    @SerialName("net_access") val netAccess: CodeNetAccess? = null,
    /**
     * Created without a task (SPEC §28.5): the workspace is ready and nothing ran yet —
     * the first message the owner writes becomes the task.
     */
    @SerialName("awaiting_first_message") val awaitingFirstMessage: Boolean = false,
    /** The agent's context window in use, last known (the ring); null = nothing ran yet / older server. */
    @SerialName("context_usage") val contextUsage: CodeContextUsage? = null,
    // SPEC §55.3: only on work-space sessions (a personal session's JSON is unchanged)
    @SerialName("space_id") val spaceId: String? = null,
    @SerialName("project_id") val projectId: String? = null,
    /** The person who started it. */
    val author: String? = null,
    /** `project` (every member with ERI Code in its project) | `private` (its author only). */
    val visibility: String? = null,
    /** The caller may delete it or change [visibility] (its author, or a space owner/admin). */
    @SerialName("can_manage") val canManage: Boolean? = null,
    /** SPEC §85: the ticket ERI works on in this session, and the way back to it (`brain://work/…`). */
    @SerialName("ticket_id") val ticketId: String? = null,
    @SerialName("ticket_link") val ticketLink: String? = null,
    /** Ticket #42: only on the create answer of a `full_auto` session: the phone approval to switch into it. */
    @SerialName("full_auto") val fullAuto: CodeFullAutoApproval? = null,
    // SPEC §495: the `eri` CLI's sessions mirrored read-only (`?include=cli`; SPEC §251, §253). An older server sends none of them.
    /** `cli` = a terminal session mirrored on the server; empty = an ERI Code session. */
    val origin: String = "",
    @SerialName("read_only") val readOnly: Boolean = false,
    /** The machine the terminal session ran on (CLI rows). */
    val machine: String? = null,
    val project: String? = null,
) {
    /** A session of the `eri` CLI, mirrored: read only, never opened through the Code session routes. */
    val isCli: Boolean get() = origin == CodeCli.ORIGIN || id.startsWith(CodeCli.ID_PREFIX)

    /** [errorRaw] read either way: an object `{code, message}` or a bare string (message only). */
    val lastError: CodeError? get() = when (val e = errorRaw) {
        null -> null
        is JsonObject -> {
            val code = (e["code"] as? JsonPrimitive)?.contentOrNull
            val msg = (e["message"] as? JsonPrimitive)?.contentOrNull
            if (code.isNullOrBlank() && msg.isNullOrBlank()) null else CodeError(code.orEmpty(), msg.orEmpty())
        }
        is JsonPrimitive -> e.contentOrNull?.takeIf { it.isNotBlank() }?.let { CodeError("", it) }
        else -> null
    }
}

@Serializable
data class CodeError(val code: String = "", val message: String = "")

/**
 * SPEC §125: a session's model as the person sees it — [label] (never the raw
 * id) and the reasoning option in force. [id] is what is stored (it may be a
 * thinking-variant alias), [model] the base registry row it stands for.
 */
@Serializable
data class CodeModelRef(
    val id: String = "",
    val model: String = "",
    val label: String = "",
    /** `off` | a level (`low`…`xhigh`) | `on`; null = the model has no reasoning choice. */
    val reasoning: String? = null,
    val paid: Boolean = false,
    val cloud: Boolean = false,
)

@Serializable
data class CodeHostAccess(
    val state: String = "off",
    val until: Double? = null,
    val by: String? = null,
    val why: String? = null,
)

/**
 * How full the agent's context window is (`context_usage` event / session field).
 * [used] is null when unknown; [estimated] = right after a compaction, until the next answer.
 * [threshold] = where the engine compacts by itself.
 */
@Serializable
data class CodeContextUsage(
    val used: Long? = null,
    val window: Long = 0,
    val percent: Double? = null,
    val threshold: Long? = null,
    val estimated: Boolean = false,
    val compactions: Int = 0,
    @SerialName("last_compaction") val lastCompaction: CodeCompaction? = null,
) {
    /** 0..100, from [percent] or [used]/[window]; null = unknown. */
    val pct: Double? get() = percent ?: used?.let { u -> if (window > 0) u * 100.0 / window else null }
}

@Serializable
data class CodeCompaction(
    val reason: String? = null,
    val before: Long? = null,
    val after: Long? = null,
    val ts: Double? = null,
)

@Serializable
data class CodeQueue(val position: Int = 0, val length: Int = 0)

/** The limits of one prompt, and how much of them the prompt running now has used (0 when idle). */
@Serializable
data class CodeBudget(
    @SerialName("wall_s") val wallS: Double = 0.0,
    @SerialName("max_llm_calls") val maxLlmCalls: Int = 0,
    @SerialName("prompt_llm_calls") val promptLlmCalls: Int = 0,
    @SerialName("prompt_elapsed_s") val promptElapsedS: Double = 0.0,
)

/** An estimated amount billed by a paid provider. */
@Serializable
data class CodeCost(val amount: Double = 0.0, val currency: String = "USD", val estimated: Boolean = true)

/** What project context the agent got at start (`memory` of the session, `context` event). */
@Serializable
data class CodeMemory(
    val sessions: Int = 0,
    val graph: Boolean = false,
    val lessons: Int = 0,
    val doc: Boolean = false,
    val chars: Int? = null,
) {
    val isEmpty: Boolean get() = sessions == 0 && !graph && lessons == 0 && !doc
}

@Serializable
data class CodeUsage(
    @SerialName("llm_calls") val llmCalls: Int = 0,
    val input: Long = 0,
    val output: Long = 0,
    @SerialName("cache_read") val cacheRead: Long = 0,
)

@Serializable
data class CodePrCi(
    val state: String = "none",
    val total: Int = 0,
    val passed: Int = 0,
    val failed: Int = 0,
    val pending: Int = 0,
)

@Serializable
data class CodePr(
    val number: Int = 0,
    val url: String = "",
    val state: String = "",
    val draft: Boolean = false,
    val merged: Boolean = false,
    @SerialName("mergeable_state") val mergeableState: String = "",
    val ci: CodePrCi = CodePrCi(),
    @SerialName("merge_ready") val mergeReady: Boolean = false,
)

@Serializable
data class CodePendingApproval(
    @SerialName("request_id") val requestId: String = "",
    val reason: String = "",
    val tool: String = "",
    val args: String = "",
    val remember: Boolean = false,
    /** SPEC §138.2: the exfiltration guard's request — «approva per la sessione» = internet for the session. */
    @SerialName("net_session") val netSession: Boolean = false,
)

/** `net_access` of a session (SPEC §138). */
@Serializable
data class CodeNetAccess(
    val state: String = "open",
    val by: String? = null,
    val at: Double? = null,
)

@Serializable
data class CodeSessionList(val results: List<CodeSession> = emptyList())

/** A top-level folder of the server's projects root (`GET /v1/code/projects?details=true`). */
@Serializable
data class CodeProject(
    val path: String,
    val git: Boolean = false,
    /** `repo` | `worktree` | `folder`. */
    val kind: String = "folder",
    val branch: String? = null,
    val dirty: Boolean? = null,
    /** The project already uses OpenSpec (`openspec/` exists). */
    val openspec: Boolean = false,
    @SerialName("openspec_specs") val openspecSpecs: Int = 0,
    // catalog fields (SPEC §28.1, `GET /v1/code/catalog`); absent in `/v1/code/projects`
    val badges: CodeBadges? = null,
    /** Where this local repository lives on the owner's forges (`origin` first). */
    @SerialName("push_targets") val pushTargets: List<CodePushTarget> = emptyList(),
    /** Work spaces (SPEC §55.2): the brain project whose primary this folder holds. */
    @SerialName("project_id") val projectId: String? = null,
    val project: CodeProjectRef? = null,
    /** SPEC §86: how many local forks (worktrees, clones of the same remote) this main project has. */
    val forks: Int = 0,
)

/** A pull request of a fork's branch, read on the forge (SPEC §86). */
@Serializable
data class CodeForkPr(val number: Int = 0, val url: String? = null, val state: String = "")

/**
 * A local fork of a main project (SPEC §86): a linked worktree or another
 * clone of the same remote. `state` = `merged` («già unito») | `active` |
 * `abandoned`; `cleanable` = merged, clean, no session: «Pulisci» may remove it.
 */
@Serializable
data class CodeFork(
    val path: String,
    val name: String = "",
    /** `worktree` | `clone`. */
    val kind: String = "worktree",
    val branch: String? = null,
    val head: String? = null,
    @SerialName("last_commit") val lastCommit: Long? = null,
    val ahead: Int? = null,
    val behind: Int? = null,
    val dirty: Boolean? = null,
    val changes: Int? = null,
    val unpushed: Int = 0,
    val state: String = "active",
    @SerialName("merged_by") val mergedBy: String? = null,
    val pr: CodeForkPr? = null,
    val cleanable: Boolean = false,
    /** Why it is kept: `not_merged`, `dirty`, `session`, `locked`, `stash`, … */
    val blocked: List<String> = emptyList(),
    /** SPEC §87 (graph): the fork branch this one is built on, and its colour index. */
    @SerialName("stacked_on") val stackedOn: String? = null,
    val colour: Int = 0,
)

/** A branch label on a graph row (SPEC §87): the default branch or a fork's branch. */
@Serializable
data class ForkGraphLabel(
    /** `default` | `fork`. */
    val kind: String = "fork",
    val name: String = "",
    val fork: String? = null,
    val state: String? = null,
    val colour: Int = 0,
    val pr: CodeForkPr? = null,
    val dirty: Boolean? = null,
    @SerialName("stacked_on") val stackedOn: String? = null,
)

/**
 * One row of the fork graph, laid out by the server (SPEC §87): the node's
 * lane, and the segments crossing the row as `[x1, y1, x2, y2, colour]` (x a
 * lane; y 0 top, 1 node, 2 bottom). A `wip` row is a dirty fork's
 * uncommitted changes, above its head.
 */
@Serializable
data class ForkGraphRow(
    val sha: String = "",
    val short: String = "",
    val lane: Int = 0,
    val segs: List<List<Int>> = emptyList(),
    val parents: List<String> = emptyList(),
    val author: String = "",
    val time: Long? = null,
    val subject: String = "",
    val colour: Int = 0,
    val wip: Boolean = false,
    val changes: Int? = null,
    val labels: List<ForkGraphLabel> = emptyList(),
)

/** `…/projects/{pid}/forks/graph` (SPEC §87). */
@Serializable
data class ForkGraph(
    val available: Boolean = true,
    val project: String? = null,
    @SerialName("default_branch") val defaultBranch: String? = null,
    val rows: List<ForkGraphRow> = emptyList(),
    val lanes: Int = 0,
    val truncated: Boolean = false,
    val forks: List<CodeFork> = emptyList(),
    @SerialName("can_clean") val canClean: Boolean = false,
) {
    /** The fork a row heads (its first fork label), for the tap → fork card. */
    fun forkOf(row: ForkGraphRow): CodeFork? {
        val l = row.labels.firstOrNull { it.kind == "fork" } ?: return null
        return forks.firstOrNull { it.branch == l.name }
    }
}

/** `GET /v1/code/forks?project=` and the Lavoro `…/projects/{pid}/forks` (SPEC §86). */
@Serializable
data class CodeForkList(
    val project: String? = null,
    @SerialName("default_branch") val defaultBranch: String? = null,
    val forks: List<CodeFork> = emptyList(),
    /** Lavoro: false when the server holds no local copy of the project's repo. */
    val available: Boolean = true,
    /** Lavoro: the caller may clean (a space owner/admin); personal: the owner always may. */
    @SerialName("can_clean") val canClean: Boolean = true,
)

@Serializable
data class CodeForkCleanupRequest(val project: String? = null, val paths: List<String> = emptyList())

@Serializable
data class CodeForkOutcome(val path: String = "", val reasons: List<String> = emptyList())

/** What a cleanup did: removed, skipped (with the reasons), failed. */
@Serializable
data class CodeForkCleanup(
    val removed: List<CodeForkOutcome> = emptyList(),
    val skipped: List<CodeForkOutcome> = emptyList(),
    val errors: List<CodeForkOutcome> = emptyList(),
)

/** Pure rules of the fork lists, shared by ERI Chat's picker and Lavoro's project page (SPEC §86). */
object CodeForks {
    private val rank = mapOf("merged" to 0, "active" to 1, "abandoned" to 2)

    /** Merged first, then active, then abandoned; the newest commit first inside. */
    fun sorted(rows: List<CodeFork>): List<CodeFork> =
        rows.sortedWith(compareBy<CodeFork> { rank[it.state] ?: 1 }.thenByDescending { it.lastCommit ?: 0L }.thenBy { it.path })

    /** What «Pulisci i fork uniti» would remove. */
    fun cleanable(rows: List<CodeFork>): List<CodeFork> = rows.filter { it.cleanable }

    fun count(rows: List<CodeFork>, state: String): Int = rows.count { it.state == state }

    /** Whole days since the last commit (null when unknown). */
    fun ageDays(f: CodeFork, nowEpochS: Long): Long? = f.lastCommit?.let { maxOf(0L, (nowEpochS - it) / 86_400L) }

    /** `↑2 ↓5`, or null when the server did not compare. */
    fun aheadBehind(f: CodeFork): String? =
        if (f.ahead == null && f.behind == null) null else "↑${f.ahead ?: 0} ↓${f.behind ?: 0}"

    /** The reasons a merged fork is kept, without the obvious `not_merged`. */
    fun keptBecause(f: CodeFork): List<String> = f.blocked.filter { it != "not_merged" }
}

/** The brain project of a work-space catalog row. */
@Serializable
data class CodeProjectRef(
    val id: String,
    val name: String = "",
    val slug: String? = null,
    @Serializable(with = PrimaryUrl::class) val primary: String? = null,
)

/**
 * `primary` of a catalog project: the server sends `{url, provider, owner, repo,
 * confirmed}` (work.public, SPEC §55); older builds sent the bare URL. Both read
 * as the URL, so one shape never breaks the whole catalog.
 */
object PrimaryUrl : JsonTransformingSerializer<String>(String.serializer()) {
    override fun transformDeserialize(element: JsonElement): JsonElement =
        if (element is JsonObject) (element["url"] as? JsonPrimitive)?.takeIf { it.isString } ?: JsonPrimitive("")
        else element
}

@Serializable
data class CodeProjectList(val root: String? = null, val results: List<CodeProject> = emptyList())

/** The badges of a catalog row: present locally, on GitHub / Forgejo, in the code graph. */
@Serializable
data class CodeBadges(
    val local: Boolean = true,
    val github: Boolean = false,
    val forgejo: Boolean = false,
    val graph: Boolean = false,
)

/** A remote of a local repository that matches one of the owner's forge connections. */
@Serializable
data class CodePushTarget(
    @SerialName("connection_id") val connectionId: String,
    /** `github` | `forgejo`. */
    val provider: String = "",
    val label: String = "",
    val remote: String? = null,
    val owner: String = "",
    val repo: String = "",
    val url: String? = null,
)

/** A forge connection usable to clone (`connections` of the catalog); never carries the token. */
@Serializable
data class CodeForgeConnection(
    val id: String,
    val provider: String = "",
    val label: String = "",
    val login: String? = null,
    @SerialName("web_url") val webUrl: String? = null,
    /** `GET …/connections?space_id=…` only: a personal connection linked to the space (not its own). */
    val linked: Boolean = false,
)

/** `GET /v1/code/catalog` (SPEC §28.1): local projects with forge/graph badges, and the connections. */
@Serializable
data class CodeCatalog(
    val projects: List<CodeProject> = emptyList(),
    val connections: List<CodeForgeConnection> = emptyList(),
    /** Work spaces (SPEC §55.2): every code project of the space, with how a session reaches it. */
    @SerialName("space_projects") val spaceProjects: List<CodeSpaceProject> = emptyList(),
)

/** A code project of a work space (`GET /v1/code/catalog` → `space_projects`). */
@Serializable
data class CodeSpaceProject(
    val id: String,
    val name: String = "",
    val slug: String? = null,
    /** The primary repository's URL, when the project has one. */
    @Serializable(with = PrimaryUrl::class) val primary: String? = null,
    /** A local folder holds the primary: a `worktree` session on it. */
    val local: Boolean = false,
    /** It can be cloned through a connection of the space. */
    val clone: Boolean = false,
)

/**
 * One option of a model's reasoning selector, as the SERVER describes it (SPEC §831): its id (sent back verbatim),
 * its wording by language, and whether it means «no reasoning». The apps hold no level names of their own.
 */
@Serializable
data class ReasoningOptionDetail(
    val id: String,
    val label: Map<String, String> = emptyMap(),
    /** This option means «no reasoning». */
    val off: Boolean = false,
    /** The option a new chat starts from, and what any unknown id resolves to. */
    @SerialName("default") val isDefault: Boolean = false,
    val hint: Map<String, String> = emptyMap(),
) {
    /** The label in [language], else English, else the first one the server sent, else null. */
    fun labelIn(language: String): String? = label[language] ?: label["en"] ?: label.values.firstOrNull()
}

/**
 * The wording the server sent for reasoning options, remembered from the last model list so that every place that
 * shows an option (the chip, the picker, a past session's step) says it the way the server does. A client with no
 * entry for an id falls back to its own resources (older servers) or to the id itself.
 */
object ReasoningLabels {
    // Immutable maps swapped atomically (@Volatile): written from network coroutines, read from composables.
    @kotlin.concurrent.Volatile private var byModel: Map<Pair<String, String>, ReasoningOptionDetail> = emptyMap()
    @kotlin.concurrent.Volatile private var byId: Map<String, ReasoningOptionDetail> = emptyMap()

    /**
     * Remember [details] of model [modelId] (SPEC §839: the wording is the model's own). The by-id map is only the
     * fallback for a place that knows no model (a past session's step); there the latest list wins.
     */
    fun record(modelId: String, details: List<ReasoningOptionDetail>) {
        if (details.isEmpty()) return
        byModel = byModel + details.associateBy { modelId to it.id }
        byId = byId + details.associateBy { it.id }
    }

    /** Old signature: no model known, only the by-id fallback is filled. */
    fun record(details: List<ReasoningOptionDetail>) {
        if (details.isEmpty()) return
        byId = byId + details.associateBy { it.id }
    }

    /** The server's wording of option [id] in [language]; null = the server said nothing about it. */
    fun of(id: String, language: String): String? = byId[id]?.labelIn(language)

    /** As [of], for the model [modelId] first. */
    fun of(id: String, language: String, modelId: String?): String? =
        (modelId?.let { byModel[it to id] } ?: byId[id])?.labelIn(language)

    /**
     * The wording of [id] in [language] from the model's own [details] (the list the picker already holds); only when
     * that holds no entry for the id, the remembered fallback.
     */
    fun resolve(id: String, language: String, details: List<ReasoningOptionDetail>): String? =
        details.firstOrNull { it.id == id }?.labelIn(language) ?: of(id, language)

    /** The server's hint for option [id] in [language] (SPEC §839), from the model's [details]; null = none. */
    fun hint(id: String, language: String, details: List<ReasoningOptionDetail>): String? {
        val h = details.firstOrNull { it.id == id }?.hint ?: return null
        return (h[language] ?: h["en"] ?: h.values.firstOrNull())?.takeIf { it.isNotBlank() }
    }
}

/**
 * SPEC §842: one stop of the chat's «Style» slider as the server describes it (`style_options` of a model row): the id
 * the client sends back (-2..2), its wording by language and whether it is the model's own (neutral) stop. The apps hold
 * no stop names, no temperature and no step: the server maps the id to a temperature.
 */
@Serializable
data class StyleOption(
    val id: Int,
    val label: Map<String, String> = emptyMap(),
    @SerialName("default") val isDefault: Boolean = false,
) {
    /** The label in [language], else English, else the first one the server sent, else the id. */
    fun labelIn(language: String): String = label[language] ?: label["en"] ?: label.values.firstOrNull() ?: id.toString()
}

/**
 * Thinking capabilities of a chat model (SPEC §37.3.1): the «Ragiona» toggle and
 * the level chip are offered only when the server says so. Older servers send none.
 */
@Serializable
data class ModelThinking(
    @SerialName("supports_thinking") val supportsThinking: Boolean = false,
    @SerialName("reasoning_levels") val reasoningLevels: List<String> = emptyList(),
    @SerialName("default_reasoning_level") val defaultReasoningLevel: String? = null,
    /** false = the model always thinks: no «Ragiona» toggle, only the level is chosen. */
    @SerialName("thinking_toggle") val thinkingToggle: Boolean = true,
    /**
     * SPEC §123: the one selector's options, in order (`off`, then the levels, or `on`
     * without levels); empty = older server, derived from the fields above.
     */
    @SerialName("reasoning_options") val reasoningOptions: List<String> = emptyList(),
    /** SPEC §123: the option a chat starts from with no choice or preference (null = older server). */
    @SerialName("default_reasoning") val defaultReasoning: String? = null,
    /** SPEC §828: what a NEW chat starts at on this model (`off` or a level), set per model where it is configured; null = older server. */
    @SerialName("default_reasoning_option") val defaultReasoningOption: String? = null,
    /** SPEC §831: the options with their wording, in the server's order; empty = older server (the fields above apply). */
    @SerialName("reasoning_options_detail") val optionsDetail: List<ReasoningOptionDetail> = emptyList(),
) {
    /** The selector's options: the server's, else derived like the server does. */
    val options: List<String>
        get() = when {
            !supportsThinking -> emptyList()
            optionsDetail.isNotEmpty() -> optionsDetail.map { it.id }
            reasoningOptions.isNotEmpty() -> reasoningOptions
            else -> (if (thinkingToggle) listOf(OFF) else emptyList()) + reasoningLevels.ifEmpty { listOf(ON) }
        }

    /** The server's starting option, else `off` (a turn without `thinking` does not reason). */
    val startOption: String?
        get() {
            val o = options
            if (o.isEmpty()) return null
            return defaultReasoning?.takeIf { it in o }
                ?: if (OFF in o) OFF else defaultReasoningLevel?.takeIf { it in o } ?: o.first()
        }

    companion object {
        const val OFF = "off"
        const val ON = "on"
    }
}

/** A model of the shared registry usable by Code (`GET /v1/code/models`, SPEC §25.4). */
@Serializable
data class CodeModelInfo(
    val id: String,
    val label: String = "",
    val provider: String = "",
    val kind: String = "",
    val paid: Boolean = false,
    val available: Boolean = true,
    @SerialName("context_window") val contextWindow: Int? = null,
    /** `executor` and/or `planner`. */
    @SerialName("code_roles") val codeRoles: List<String> = emptyList(),
    @SerialName("cost_note") val costNote: String? = null,
    /** Why it is not available. */
    val reason: String? = null,
    /** Paid models: the provider's price per million tokens. */
    val cost: ModelCost? = null,
    /** SPEC §73: a cloud model — the turn leaves the server for the provider. */
    val cloud: Boolean = false,
    /** `anthropic` | `openai` | `gemini` | `mistral` | `openrouter` (bring-your-own-key models). */
    val vendor: String? = null,
    /** Whose key: `own` or `space` (a work space's key). */
    val key: String? = null,
    @SerialName("supports_thinking") val supportsThinking: Boolean = false,
    @SerialName("reasoning_levels") val reasoningLevels: List<String> = emptyList(),
    @SerialName("default_reasoning_level") val defaultReasoningLevel: String? = null,
    /** The model reads images. */
    val vision: Boolean = false,
    /** The chat's default model (`default_model`): answers when no `model` is sent. */
    @SerialName("default") val isDefault: Boolean = false,
    /** false = the model always thinks: no «Ragiona» toggle, only the level is chosen. */
    @SerialName("thinking_toggle") val thinkingToggle: Boolean = true,
    @SerialName("reasoning_options") val reasoningOptions: List<String> = emptyList(),
    @SerialName("default_reasoning") val defaultReasoning: String? = null,
    @SerialName("default_reasoning_option") val defaultReasoningOption: String? = null,
    @SerialName("reasoning_options_detail") val reasoningOptionsDetail: List<ReasoningOptionDetail> = emptyList(),
    /** SPEC §125 (Code): the option a new choice of this model starts from; null = no reasoning. */
    @SerialName("start_reasoning") val startReasoning: String? = null,
    /** SPEC §125 (Code): this row is only a thinking variant of the row [variantOf] (folded in the pickers). */
    @SerialName("variant_of") val variantOf: String? = null,
    /** SPEC §125 (Code): the reasoning option the variant [variantOf] stands for. */
    @SerialName("variant_reasoning") val variantReasoning: String? = null,
    /** SPEC §723: one line for the picker, by language (`it`, `en`); empty = none (the row shows tag and price only). */
    val description: Map<String, String> = emptyMap(),
    /** SPEC §842: the Style slider shows while reasoning is off / on; false and empty = no slider (a fixed temperature). */
    @SerialName("style_adjustable") val styleAdjustable: Boolean = false,
    @SerialName("style_adjustable_thinking") val styleAdjustableThinking: Boolean = false,
    @SerialName("style_options") val styleOptions: List<StyleOption> = emptyList(),
) {
    /** The description in [language], else English, else none. */
    fun descriptionIn(language: String): String = description[language] ?: description["en"] ?: ""

    /** Thinking capabilities of this model. */
    val thinking: ModelThinking
        get() = ModelThinking(supportsThinking, reasoningLevels, defaultReasoningLevel, thinkingToggle,
            reasoningOptions, defaultReasoning, defaultReasoningOption, reasoningOptionsDetail)
}

/** Price of a paid model, per million tokens. */
@Serializable
data class ModelCost(
    @SerialName("input_per_mtok") val inputPerMtok: Double? = null,
    @SerialName("output_per_mtok") val outputPerMtok: Double? = null,
    val currency: String = "USD",
    /** The provider's cache-read price, when the source has one (shown in the detail only). */
    @SerialName("cache_read_per_mtok") val cacheReadPerMtok: Double? = null,
)

/** `GET /v1/models/paid/usage?ref=…`: what a conversation (or a Code session) cost. */
@Serializable
data class PaidUsage(
    val total: PaidAmount? = null,
    val month: PaidAmount? = null,
)

@Serializable
data class PaidAmount(val amount: Double = 0.0, val currency: String = "USD")

/** SPEC §839.5: the server's attachment limits per turn (`attachments` of the registry); absent = older server. */
@Serializable
data class AttachmentLimits(
    @SerialName("max_files") val maxFiles: Int = 0,
    @SerialName("max_bytes") val maxBytes: Long = 0,
)

/**
 * What a surface (ERI Chat, ERI Code) does with the ONE model catalog (`surface` of `GET /v1/models/registry`): the picker is the
 * same component everywhere, and this is the data that tells it which of its parts apply. A server that does not send it (older)
 * gets the defaults of the surface the client is on ([CHAT], [CODE]).
 */
@Serializable
data class PickerSurface(
    val name: String = "",
    val sliders: PickerSliderFlags = PickerSliderFlags(),
    /** A «default model» row that means «no model picked» (Chat sends no `model`); Code always names its executor. */
    @SerialName("default_row") val defaultRow: Boolean = true,
    /** The person's pinned cloud models decide the «Cloud API» group (and the stars). */
    val pins: Boolean = true,
    /** The phone's own model is a choice: it runs without the server's tools, so it is never a Code executor. */
    @SerialName("on_device") val onDevice: Boolean = true,
    /** The roles the surface fills (ERI Code: `executor`, `planner`); empty = none. */
    val roles: List<String> = emptyList(),
) {
    companion object {
        val CHAT = PickerSurface(name = "chat")
        val CODE = PickerSurface(name = "code", sliders = PickerSliderFlags(reasoning = true, style = false), defaultRow = false,
            pins = true, onDevice = false, roles = listOf("executor", "planner"))
    }
}

/** Which sliders of the picker's card a surface shows (a slider also needs the model to offer stops). */
@Serializable
data class PickerSliderFlags(val reasoning: Boolean = true, val style: Boolean = true)

@Serializable
data class CodeModelList(
    val results: List<CodeModelInfo> = emptyList(),
    /** `code_executor`, `code_planner`. */
    val defaults: Map<String, String> = emptyMap(),
    /** Capabilities of «Automatico» (no model picked). Null = older server. */
    val auto: ModelThinking? = null,
    /** The default chat model, named (null = older server: show «Automatico»). */
    @SerialName("default_model") val defaultModel: CodeModelInfo? = null,
    /** The list is a work space's (SPEC §73.2): only the space's own keys' models, never a member's personal key. */
    @SerialName("space_scoped") val spaceScoped: Boolean = false,
    /** SPEC §839.5: how many files and bytes a turn may carry; null = older server (the app's constants apply). */
    val attachments: AttachmentLimits? = null,
    /** What the surface this list was asked for does with the catalog; null = older server (the client's own defaults). */
    val surface: PickerSurface? = null,
) {
    /** Remember the server's wording of the reasoning options of every model in this list (see [ReasoningLabels]). */
    fun recordReasoningLabels(): CodeModelList {
        results.forEach { ReasoningLabels.record(it.id, it.reasoningOptionsDetail) }
        defaultModel?.let { ReasoningLabels.record(it.id, it.reasoningOptionsDetail) }
        auto?.let { ReasoningLabels.record(it.optionsDetail) }
        return this
    }
}

@Serializable
data class CodeCreateRequest(
    /** `worktree` | `new` | `direct` | `clone`. */
    val mode: String,
    /** Empty = an empty, ready session: the first message is written inside it (SPEC §28.5). */
    val task: String = "",
    val path: String? = null,
    val slug: String? = null,
    val model: String? = null,
    @SerialName("planner_model") val plannerModel: String? = null,
    /** SPEC §125: an option of [model]'s `reasoning_options`; null (not sent) = a model without options. */
    val reasoning: String? = null,
    @SerialName("planner_reasoning") val plannerReasoning: String? = null,
    val check: String? = null,
    // new unified execution mode (SPEC §25)
    /** `classic` | `plan` | `semi_auto` | `full_auto`; null = the server's default (classic). */
    @SerialName("code_mode") val codeMode: String? = null,
    /** Plan mode only: run tasks one by one. */
    @SerialName("plan_tasks") val planTasks: Boolean? = null,
    /** Consent to create `openspec/` in the project (plan without OpenSpec, or a new project). */
    @SerialName("openspec_init") val openspecInit: Boolean? = null,
    /** Semi-auto / Full-auto: the owner confirmed the warning. */
    @SerialName("auto_confirmed") val autoConfirmed: Boolean? = null,
    /** Full-auto at creation: the approval id (required; full_auto at creation is refused without it). */
    @SerialName("full_auto_approval") val fullAutoApproval: String? = null,
    // legacy (older clients)
    /** `classic` | `plan` | `task` | `auto`; null = the server's default (classic). */
    @SerialName("session_mode") val sessionMode: String? = null,
    /** `clone` (and `fetch` from a forge): the connection; `clone` also the repository. */
    @SerialName("connection_id") val connectionId: String? = null,
    @SerialName("repo_owner") val repoOwner: String? = null,
    @SerialName("repo_name") val repoName: String? = null,
    /** `worktree`: refresh `origin` first and branch off its default branch (SPEC §28). */
    val fetch: Boolean? = null,
    /** Work spaces (SPEC §55.2): the project of the session; optional for a worktree. */
    @SerialName("project_id") val projectId: String? = null,
    /** Work spaces: `project` (default) | `private`. Refused in the personal space (`code.work_only`). */
    val visibility: String? = null,
    /** SPEC §145: «Manda a ERI Code» — an artifact the session may read with read_artifact. */
    @SerialName("artifact_id") val artifactId: String? = null,
)

/**
 * SPEC §145: how ERI Code opens a project (`GET /v1/code/projects/{id}/checkout`):
 * a local folder ([mode] `worktree` / `direct` + [path]) or a clone of its primary.
 */
@Serializable
data class CodeCheckout(
    @SerialName("project_id") val projectId: String = "",
    val name: String = "",
    val slug: String = "",
    /** null = the personal space. */
    @SerialName("space_id") val spaceId: String? = null,
    val mode: String = "",
    val path: String? = null,
    @SerialName("connection_id") val connectionId: String? = null,
    @SerialName("repo_owner") val repoOwner: String? = null,
    @SerialName("repo_name") val repoName: String? = null,
)

/**
 * SPEC §125: `POST /v1/code/sessions/{id}/model`, between prompts. [model] null
 * (not sent) = keep the current model and change only [reasoning].
 */
/** SPEC §193.2: «Secondo parere» — `POST /v1/history/conversations/{id}/second-opinion`. */
@Serializable
data class SecondOpinionRequest(
    val model: String,
    val question: String = "",
)

@Serializable
data class SecondOpinionResult(
    @SerialName("message_id") val messageId: String = "",
    val text: String = "",
    val model: String = "",
    val label: String = "",
)

@Serializable
data class CodeAdvisor(
    val enabled: Boolean = false,
    val model: String? = null,
    val label: String? = null,
)

/** SPEC §193: `POST /v1/code/sessions/{id}/advisor` — turn the advisor on (with its API model) or off. */
@Serializable
data class CodeAdvisorRequest(
    val enabled: Boolean,
    val model: String? = null,
)

@Serializable
data class CodeModelChangeRequest(
    val model: String? = null,
    val reasoning: String? = null,
)

@Serializable
data class CodeMessageRequest(
    val text: String,
    val delivery: String = "prompt",
    /** SPEC §25.18: the names of already-uploaded files (`.uploads/`) to attach. */
    val attachments: List<String> = emptyList(),
)

@Serializable
data class CodeFinishRequest(
    /** `keep` | `discard` | `pr` (worktree) | `publish` (new project: create a repo on a forge). */
    val action: String,
    val message: String = "",
    /** `pr` / `publish`: the forge connection (`GET /v1/code/capabilities`); null = the server's default. */
    @SerialName("connection_id") val connectionId: String? = null,
    /** `publish`: repository name (default: the project folder) and visibility. */
    @SerialName("repo_name") val repoName: String? = null,
    val private: Boolean? = null,
)

@Serializable
data class CodeFinishResult(
    val action: String? = null,
    val branch: String? = null,
    val commit: String? = null,
    @SerialName("pr_url") val prUrl: String? = null,
    /** `approval_pending` for a draft PR: the phone decides. */
    val status: String? = null,
    @SerialName("approval_id") val approvalId: String? = null,
)

@Serializable
data class CodeCheckResult(val ok: Boolean? = null, val rc: Int? = null, val output: String = "")

@Serializable
data class CodeFileStat(
    val path: String = "",
    val added: Int? = null,
    val removed: Int? = null,
    /** `added` | `modified` | `deleted` | `unchanged`. */
    val status: String = "modified",
)

@Serializable
data class CodeDiff(
    val base: String? = null,
    val files: List<CodeFileStat> = emptyList(),
    val diff: String = "",
    val truncated: Boolean = false,
)

/** One forge connection of the owner (managed from the dashboard). */
@Serializable
data class CodeConnection(
    val id: String,
    val label: String = "",
    val login: String? = null,
    @SerialName("web_url") val webUrl: String? = null,
    /** SPEC §89: the person's «Connetti GitHub» (the GitHub App): pushes and PRs, no new repositories. */
    val app: Boolean = false,
)

/** What a forge (`github` | `forgejo`) can do with the owner's connections. */
@Serializable
data class CodeForgeCaps(
    val connected: Boolean = false,
    /** At least one connection passed its test. */
    val usable: Boolean = false,
    val push: Boolean = false,
    val pr: Boolean = false,
    @SerialName("create_repo") val createRepo: Boolean = false,
    @SerialName("pr_kind") val prKind: String? = null,
    val connections: List<CodeConnection> = emptyList(),
)

/** `GET /v1/code/capabilities`; a server without the endpoint (404) has no forge. */
@Serializable
data class CodeCapabilities(
    val providers: Map<String, CodeForgeCaps> = emptyMap(),
    /** mode → the finish actions it offers (`worktree`: keep, discard, pr; `new`: …, publish). */
    @SerialName("finish_actions") val finishActions: Map<String, List<String>> = emptyMap(),
) {
    /** A connection a draft PR (`pr`) or a new repository (`publish`) can go to. */
    data class Target(val provider: String, val connection: CodeConnection)

    fun targets(action: String): List<Target> = providers.entries.flatMap { (prov, c) ->
        val ok = c.usable && c.push && (if (action == "publish") c.createRepo else c.pr)
        // the install's GitHub App (`id = "app"`, SPEC §88) pushes and opens PRs, never creates repositories
        // and neither does «Connetti GitHub» (`app = true`, SPEC §89)
        if (ok) c.connections.filter { action != "publish" || (it.id != "app" && !it.app) }.map { Target(prov, it) }
        else emptyList()
    }

    /** The server offers [action] for a session in [mode] (true when it does not say). */
    fun offers(mode: String, action: String): Boolean = finishActions[mode]?.contains(action) ?: true
}

/** One event of a mirrored terminal session (`GET /v1/code/cli/sessions/{id}/events`). */
@Serializable
data class CodeCliEvent(
    val id: String = "",
    val seq: Int = 0,
    val ts: Double? = null,
    /** `message` | `tool_call` | `tool_result` | `model` | anything a newer CLI adds. */
    val kind: String = "",
    val body: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class CodeCliEvents(val results: List<CodeCliEvent> = emptyList())

/** `GET /v1/code/sessions/{id}/events?wait=0`: the events after a seq. */
@Serializable
data class CodeEventsSnapshot(val seq: Int = 0, val events: List<JsonObject> = emptyList())

object CodeStatus {
    const val RUNNING = "running"
    const val QUEUED = "queued"
    const val STARTING = "starting"
    const val WAITING_APPROVAL = "waiting_approval"
    const val PENDING_APPROVAL = "pending_approval"
    const val IDLE = "idle"
    const val FINISHED = "finished"
    const val DISCARDED = "discarded"
    const val DENIED = "denied"
    const val ERROR = "error"

    /** The agent is working (a prompt is in flight). */
    fun isActive(status: String) = status == RUNNING || status == QUEUED || status == STARTING || status == WAITING_APPROVAL

    /** Nothing more can happen in the session. */
    fun isClosed(status: String) = status == FINISHED || status == DISCARDED || status == DENIED

}

// ── session modes (SPEC §25.16) ─────────────────────────────────────────────

/** One task of the plan's `tasks.md` («1.2 Add the slug helper»). */
@Serializable
data class CodePlanTask(
    val id: String = "",
    val text: String = "",
    val done: Boolean = false,
    /** The `## heading` of tasks.md it is under; null = none. */
    val section: String? = null,
)

/** Why the plan stopped (blocked / failed). */
@Serializable
data class CodePlanError(
    val code: String? = null,
    val message: String = "",
    /** The task that failed, if any. */
    val task: String? = null,
    /** What failed at verification (`check`, `validate`, `review`, `archive`). */
    val failed: List<String> = emptyList(),
)

/** `openspec validate` (and the plan's own validation before review). */
@Serializable
data class CodePlanValidation(val ok: Boolean? = null, val output: String = "")

/** The agent's review of the work (Plan mode): ok true / false / null (no verdict). */
@Serializable
data class CodePlanReview(val ok: Boolean? = null, val text: String = "")

@Serializable
data class CodePlanVerify(
    val check: CodeCheckResult? = null,
    val validate: CodePlanValidation? = null,
    val review: CodePlanReview? = null,
)

/**
 * The plan of a Plan / Task session. States: `exploring` · `proposed` ·
 * `revising` · `approved` · `applying` · `blocked` · `verifying` · `archived` ·
 * `failed` · `rejected` (null before the first message).
 */
@Serializable
data class CodePlan(
    val state: String? = null,
    /** The OpenSpec change id. */
    val change: String? = null,
    val revision: Int = 0,
    /** The task running now. */
    val current: String? = null,
    val error: CodePlanError? = null,
    val verify: CodePlanVerify? = null,
    val validation: CodePlanValidation? = null,
    @SerialName("archived_as") val archivedAs: String? = null,
    /** Task mode: a light proposal, no review stop. */
    val light: Boolean = false,
    /** The runner will create `openspec/` in the project. */
    val init: Boolean = false,
    val done: Int = 0,
    val total: Int = 0,
    /** Absent in the summaries (`done.plan`): keep the ones known. */
    val tasks: List<CodePlanTask>? = null,
)

@Serializable
data class CodeAutoCaps(
    @SerialName("wall_s") val wallS: Double = 0.0,
    @SerialName("llm_calls") val llmCalls: Int = 0,
    val failures: Int = 0,
    val registries: Boolean = false,
)

@Serializable
data class CodeAutoUsed(
    @SerialName("wall_s") val wallS: Double = 0.0,
    @SerialName("llm_calls") val llmCalls: Int = 0,
    val failures: Int = 0,
    @SerialName("auto_approved") val autoApproved: Int = 0,
)

/** Auto mode: its hard caps per session and what was used of them. */
@Serializable
data class CodeAuto(val caps: CodeAutoCaps = CodeAutoCaps(), val used: CodeAutoUsed = CodeAutoUsed())

/** Ticket #42: where the automatic safety net of a risky action landed (git ref, backup file, …). */
@Serializable
data class CodeRiskySafety(
    val ref: String? = null,
    val sha: String? = null,
    val backup: String? = null,
    @SerialName("backup_tag") val backupTag: String? = null,
)

/**
 * Ticket #42: one risky action of a run, in every mode (Classic/Semi-auto/Full-auto share the
 * same ask list; the automatic safety net always runs): `done.risky` (SPEC update 26/10).
 */
@Serializable
data class CodeRiskyItem(
    val at: String? = null,
    val category: String = "",
    val tool: String = "",
    val what: String = "",
    /** `auto` | `approved` | `rule`. */
    val how: String? = null,
    val safety: CodeRiskySafety? = null,
)

@Serializable
data class CodePlanSpec(val path: String = "", val text: String = "")

/** The change's documents (Markdown), from `GET …/plan`. */
@Serializable
data class CodePlanDocs(
    val change: String? = null,
    val path: String? = null,
    val proposal: String? = null,
    val design: String? = null,
    val tasks: String? = null,
    val specs: List<CodePlanSpec> = emptyList(),
    @SerialName("skip_specs") val skipSpecs: Boolean = false,
)

/** `GET /v1/code/sessions/{id}/plan`. */
@Serializable
data class CodePlanResponse(
    val plan: CodePlan? = null,
    @SerialName("session_mode") val sessionMode: String? = null,
    val docs: CodePlanDocs? = null,
)

/** `POST …/plan/review`: `approve` | `revise` (feedback required) | `reject`. */
@Serializable
data class CodePlanReviewRequest(val action: String, val feedback: String = "")

/** `POST …/mode`: unified code mode request (SPEC §25). */
@Serializable
data class CodeModeRequest(
    @SerialName("code_mode") val codeMode: String,
    @SerialName("plan_tasks") val planTasks: Boolean? = null,
    @SerialName("openspec_init") val openspecInit: Boolean? = null,
    val confirmed: Boolean? = null,
    @SerialName("approval_id") val approvalId: String? = null,
)

/** `POST …/mode`: unified code mode result. May contain full_auto approval state. */
@Serializable
data class CodeModeResult(
    @SerialName("code_mode") val codeMode: String? = null,
    val from: String? = null,
    val changed: Boolean = false,
    @SerialName("session_mode") val sessionMode: String? = null,
    @SerialName("code_modes") val codeModes: List<String> = emptyList(),
    val status: String? = null,
    @SerialName("approval_id") val approvalId: String? = null,
)

/** Full-auto approval state in create/mode response. */
@Serializable
data class CodeFullAutoApproval(
    val status: String = "approval_pending",
    @SerialName("approval_id") val approvalId: String? = null,
    val reason: String? = null,
)

/** Legacy mode/permission request types (kept for backward compatibility) */

/** `POST …/mode`: only to a STRICTER mode (legacy session_mode). */
@Serializable
data class CodeSessionModeRequest(
    @SerialName("session_mode") val sessionMode: String,
    @SerialName("openspec_init") val openspecInit: Boolean? = null,
)

/** `POST …/mode` with a permission mode (SPEC §25.17): any time; a looser Auto/Bypass needs [confirmed]. */
@Serializable
data class CodePermissionRequest(
    @SerialName("permission_mode") val permissionMode: String,
    val confirmed: Boolean? = null,
)

@Serializable
data class CodePermissionResult(
    @SerialName("permission_mode") val permissionMode: String? = null,
    val from: String? = null,
    val changed: Boolean = false,
    @SerialName("permission_modes") val permissionModes: List<String> = emptyList(),
)

/** A space reference in the unified catalog. */
@Serializable
data class CodeSpaceRef(
    val id: String,
    val name: String = "",
    val kind: String = "",
)

/** Last commit information of a folder. */
@Serializable
data class CodeLastCommit(
    val sha: String? = null,
    val subject: String? = null,
    val date: String? = null,
)

/** A folder row in the unified catalog (unlinked or part of a project). */
@Serializable
data class CodeFolderRow(
    val path: String,
    val branch: String? = null,
    val dirty: Boolean? = null,
    val git: Boolean = true,
    val kind: String = "folder",
    @SerialName("last_commit") val lastCommit: CodeLastCommit? = null,
)

/** A unified project with its space and folders. */
@Serializable
data class CodeUnifiedProject(
    val id: String,
    val name: String = "",
    val slug: String = "",
    @Serializable(with = PrimaryUrl::class) val primary: String? = null,
    val space: CodeSpaceRef? = null,
    @SerialName("code_paths") val codePaths: List<String> = emptyList(),
    val folders: List<CodeFolderRow> = emptyList(),
)

/** `GET /v1/code/catalog/all` (personal space only, ERI Code owner only): unified project list for the new-session picker. */
@Serializable
data class CodeCatalogAll(
    val projects: List<CodeUnifiedProject> = emptyList(),
    val unlinked: List<CodeFolderRow> = emptyList(),
    val spaces: List<CodeSpaceRef> = emptyList(),
)

/** The kind of new project (SPEC §112). */
enum class NewProjectKind(val wire: String) {
    SCRATCH("scratch"), FORK("fork"), LOCAL("local");
    companion object {
        fun fromWire(w: String?): NewProjectKind? = values().firstOrNull { it.wire == w }
    }
}

/** Request body for `POST /v1/code/projects` (SPEC §112). */
@Serializable
data class NewProjectRequest(
    val kind: String,
    val name: String? = null,
    @SerialName("space_id") val spaceId: String? = null,
    val description: String = "",
    @SerialName("connection_id") val connectionId: String? = null,
    @SerialName("repo_owner") val repoOwner: String? = null,
    val private: Boolean = true,
    val license: String? = null,
    val gitignore: String? = null,
    @SerialName("source_url") val sourceUrl: String? = null,
    @SerialName("git_init") val gitInit: Boolean = true,
    @SerialName("brain_project") val brainProject: Boolean = true,
    @SerialName("open_session") val openSession: Boolean = false,
    val task: String? = null,
    val model: String? = null,
)

/**
 * The space «Nuovo progetto» acts in (SPEC §126): the default personal context
 * (`GET /v1/code/projects/space`, [source] tells where the default came from) or one
 * entry of the «Dove» picker (the person's spaces, [source] null there).
 */
@Serializable
data class NewProjectSpace(
    val id: String,
    /** `work` | `personal`. */
    val kind: String = "personal",
    val name: String = "",
    /** `GET /v1/code/projects/space` only: `setting` | `auto`. */
    val source: String? = null,
) {
    val isWork: Boolean get() = kind == "work"
}

/** `GET /v1/code/projects/space` (SPEC §126): where «Nuovo progetto» creates a project by default. */
@Serializable
data class CodeProjectsSpaceResponse(val space: NewProjectSpace)

/** The remote repo info in a NewProjectResult. */
@Serializable
data class NewProjectRepo(
    val full: String? = null,
    val url: String? = null,
    @SerialName("default_branch") val defaultBranch: String? = null,
    val private: Boolean? = null,
    val reused: Boolean? = null,
)

/** Response from `POST /v1/code/projects` or `GET /v1/code/projects/new/{key}` (SPEC §112). */
@Serializable
data class NewProjectResult(
    val key: String = "",
    val status: String = "",
    val kind: String? = null,
    @SerialName("space_id") val spaceId: String? = null,
    /** SPEC §126: the space it landed in, named. */
    val space: NewProjectSpace? = null,
    val name: String? = null,
    val repo: NewProjectRepo? = null,
    val upstream: String? = null,
    val folder: String? = null,
    /** SPEC §126: the folder's full path on the server (`folder` is the name/relative path). */
    @SerialName("folder_path") val folderPath: String? = null,
    @SerialName("project_id") val projectId: String? = null,
    @SerialName("chat_folder_id") val chatFolderId: String? = null,
    @SerialName("session_id") val sessionId: String? = null,
    /** SPEC §126: a dashboard path (`/?space=…&project=…`); open it on the web, never fetch it. */
    @SerialName("project_url") val projectUrl: String? = null,
    @SerialName("approval_id") val approvalId: String? = null,
    @SerialName("approval_status") val approvalStatus: String? = null,
    /** `code.xxx: message` when `status` is `error` (a plain string). */
    val error: String? = null,
    val approval: io.github.enricof64.eri.shared.model.ApprovalCard? = null,
)
