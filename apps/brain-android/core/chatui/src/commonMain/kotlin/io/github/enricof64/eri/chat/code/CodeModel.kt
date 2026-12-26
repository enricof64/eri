// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.code

import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.CodeCheckResult
import io.github.enricof64.eri.shared.history.CodeContextUsage
import io.github.enricof64.eri.shared.history.CodeFileStat
import io.github.enricof64.eri.shared.history.CodeFinishResult
import io.github.enricof64.eri.shared.history.CodePendingApproval
import io.github.enricof64.eri.shared.history.CodeAuto
import io.github.enricof64.eri.shared.history.CodeBudget
import io.github.enricof64.eri.shared.history.CodePlan
import io.github.enricof64.eri.shared.history.CodePlanTask
import io.github.enricof64.eri.shared.history.CodeMemory
import io.github.enricof64.eri.shared.history.CodeRiskyItem
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeUsage
import io.github.enricof64.eri.shared.history.ModelCost
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull

/** One prompt of a Code session: what was asked, the steps, the answer. */
/** A file the phone sent into the session (SPEC §25.18); `image` = it can be shown in the bubble. */
data class CodeAttachment(
    val name: String,
    val image: Boolean = false,
    val size: Long = 0,
)

data class CodeTurn(
    val user: String? = null,
    /** The files uploaded with this message (SPEC §25.18); older servers send none. */
    val attachments: List<CodeAttachment> = emptyList(),
    /** `prompt` | `steer` | `follow_up`. */
    val delivery: String = "prompt",
    val steps: List<ChatStep> = emptyList(),
    /** The answer streaming now (flushed into a `text` step when a tool starts). */
    val text: String = "",
    /** `ok` | `aborted` | `timeout` | `stall` | `loop` | `budget` | `error` | `interrupted`; null = running. */
    val outcome: String? = null,
    val error: String? = null,
    /** `done.error_code` (P3, see [CodeErrors]); null = none or an older server. */
    val errorCode: String? = null,
    /** Ticket #42: the risky actions of this run (`done.risky`); empty = none or an older server. */
    val risky: List<CodeRiskyItem> = emptyList(),
)

/** The output of one bash call (tail), for the terminal pane. */
data class TerminalOut(val toolCallId: String, val command: String?, val text: String, val final: Boolean)

/** A session as its event stream tells it (SPEC §25.5): rebuilt from seq 0, then kept up to date. */
data class CodeLive(
    val seq: Int = 0,
    val status: String = "",
    val queuePosition: Int? = null,
    /** How many prompts are queued in total (P3). */
    val queueLength: Int? = null,
    val turns: List<CodeTurn> = emptyList(),
    val terminals: List<TerminalOut> = emptyList(),
    val files: Map<String, CodeFileStat> = emptyMap(),
    val pending: List<CodePendingApproval> = emptyList(),
    /** request id → approved, for the requests already answered. */
    val resolved: Map<String, Boolean> = emptyMap(),
    val usage: CodeUsage? = null,
    val check: CodeCheckResult? = null,
    val finished: CodeFinishResult? = null,
    val engineStatus: String? = null,
    /** Limits of a prompt and what the running one used (P3 `usage` event). */
    val budget: CodeBudget? = null,
    /** The project context given to the agent (P3 `context` event). */
    val context: CodeMemory? = null,
    /** `parked` | `restored` (P3 `workspace` event); null = nothing happened. */
    val workspace: String? = null,
    /** The plan as the stream last told it (`plan` event, `done.plan`); null = use the session's. */
    val plan: CodePlan? = null,
    /** The unified code mode after a `mode` event (SPEC §25); null = use the session's. */
    val codeMode: String? = null,
    /** The workflow session mode after a `mode` event (classic|plan|task); null = use the session's. */
    val sessionMode: String? = null,
    /** Task mode: the commits after each task (`checkpoint` events). */
    val checkpoints: List<CodeCheckpoint> = emptyList(),
    /** Semi-auto/Full-auto mode: caps and usage from `done.auto`. */
    val auto: CodeAuto? = null,
    /** The agent's context window in use (`context_usage` event); null = use the session's. */
    val contextUsage: CodeContextUsage? = null,
    /** The permission mode after a `permission_mode` event (SPEC §25.17, legacy); null = use the session's. */
    val permissionMode: String? = null,
    /** What the agent does right now (`activity` event, SPEC §90); null = nothing (or an older server). */
    val activity: CodeActivity? = null,
    /** SPEC §125: the model id after a `model` event; null = use the session's. */
    val model: String? = null,
) {
    /** A compaction is under way (its divider step is `running`). */
    val compacting: Boolean get() = turns.lastOrNull()?.steps?.any { it.kind == ChatStep.COMPACTION && it.status == "running" } == true
    val running: Boolean get() = turns.lastOrNull()?.let { it.outcome == null && it.user != null } == true
}

/** A Task-mode commit after a task (`checkpoint {task, commit, error?}`). */
data class CodeCheckpoint(val task: String?, val commit: String?, val error: String? = null)

/** Pure reducer of the Code event stream: unit-tested without Android. */
object CodeReducer {
    const val MAX_TERMINALS = 30
    /** Older servers (SPEC §25.17, superseded by the unified `code_mode`, ticket #42): the only valid values. */
    private val LEGACY_PERMISSION_MODES = setOf("ask", "auto", "plan", "bypass")
    /** Outcome of a turn that went on in the next one (steer, follow-up). */
    const val CONTINUED = "continued"
    /** The phone's clock for [CodeActivity.receivedAt] (tests pin it). */
    var clock: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() }

    fun applyAll(s: CodeLive, events: List<JsonObject>): CodeLive = events.fold(s, ::apply)

    fun apply(s: CodeLive, ev: JsonObject): CodeLive {
        val seq = ev.int("seq") ?: 0
        // a reconnect replays from the last seq: never apply one twice
        if (seq != 0 && seq <= s.seq) return s
        val next = reduce(s, ev)
        return if (seq > next.seq) next.copy(seq = seq) else next
    }

    private fun reduce(s: CodeLive, ev: JsonObject): CodeLive = when (ev.str("type")) {
        "status" -> s.copy(status = ev.str("status") ?: s.status, queuePosition = ev.int("position"), queueLength = ev.int("length"))
        "user_message" -> {
            // a steer / follow-up (or a queued prompt) while a run is going: the run
            // goes on in the new turn, the previous one closes without an outcome
            val prev = s.turns.map { if (it.outcome == null) it.copy(outcome = CONTINUED) else it }
            val atts = (ev["attachments"] as? JsonArray)?.mapNotNull { a ->
                (a as? JsonObject)?.let { j ->
                    val n = j.str("name").orEmpty()
                    if (n.isEmpty()) null else CodeAttachment(n, j.bool("image") == true,
                        (j["size"] as? JsonPrimitive)?.longOrNull ?: 0L)
                }
            } ?: emptyList()
            s.copy(turns = prev + CodeTurn(user = ev.str("text").orEmpty(), attachments = atts,
                delivery = ev.str("delivery") ?: "prompt"))
        }
        "text_delta" -> withLast(s) { it.copy(text = it.text + (ev.str("delta") ?: "")) }
        "step" -> {
            val step = (ev["step"] as? JsonObject)?.let { runCatching { BrainJson.decodeFromJsonElement(ChatStep.serializer(), it) }.getOrNull() }
            if (step == null) s else withLast(s) { t ->
                t.copy(steps = StepTimeline.apply(t.steps, step), text = if (step.kind == ChatStep.TEXT) "" else t.text)
            }
        }
        "terminal" -> {
            val id = ev.str("tool_call_id").orEmpty()
            val cmd = s.turns.asReversed().firstNotNullOfOrNull { t -> t.steps.firstOrNull { it.id == id }?.args }
            val out = TerminalOut(id, cmd, ev.str("text").orEmpty(), ev.bool("final") == true)
            val i = s.terminals.indexOfFirst { it.toolCallId == id }
            val list = if (i < 0) s.terminals + out else s.terminals.toMutableList().also { it[i] = out.copy(command = out.command ?: it[i].command) }
            s.copy(terminals = list.takeLast(MAX_TERMINALS))
        }
        "file_changed" -> fileStat(ev)?.let { f -> s.copy(files = s.files + (f.path to f)) } ?: s
        "approval_pending" -> {
            val p = CodePendingApproval(ev.str("request_id").orEmpty(), ev.str("reason").orEmpty(), ev.str("tool").orEmpty(), ev.str("args").orEmpty(),
                remember = ev.bool("remember") == true, netSession = ev.bool("net_session") == true)
            s.copy(pending = s.pending.filterNot { it.requestId == p.requestId } + p, status = "waiting_approval")
        }
        "approval_resolved" -> {
            val rid = ev.str("request_id").orEmpty()
            s.copy(pending = s.pending.filterNot { it.requestId == rid }, resolved = s.resolved + (rid to (ev.bool("approved") == true)))
        }
        "usage" -> {
            val b = ev["budget"] as? JsonObject
            s.copy(
                usage = CodeUsage(ev.int("llm_calls") ?: 0, ev.long("input"), ev.long("output"), ev.long("cache_read")),
                budget = if (b == null && ev["prompt_llm_calls"] == null) s.budget else CodeBudget(
                    wallS = b?.double("wall_s") ?: s.budget?.wallS ?: 0.0,
                    maxLlmCalls = b?.int("max_llm_calls") ?: s.budget?.maxLlmCalls ?: 0,
                    promptLlmCalls = ev.int("prompt_llm_calls") ?: 0,
                    promptElapsedS = ev.double("prompt_elapsed_s") ?: 0.0,
                ),
            )
        }
        "context" -> s.copy(context = CodeMemory(ev.int("sessions") ?: 0, ev.bool("graph") == true, ev.int("lessons") ?: 0,
            ev.bool("doc") == true, ev.int("chars")))
        "workspace" -> s.copy(workspace = ev.str("state") ?: s.workspace)
        "check" -> s.copy(check = CodeCheckResult(ev.bool("ok"), ev.int("rc"), ev.str("output").orEmpty()))
        "done" -> {
            val files = (ev["files"] as? kotlinx.serialization.json.JsonArray)?.mapNotNull { (it as? JsonObject)?.let(::fileStat) }
            val outcome = ev.str("status") ?: "error"
            val risky = (ev["risky"] as? JsonArray)?.mapNotNull { (it as? JsonObject)?.let(::decodeRisky) } ?: emptyList()
            withLast(s) { t ->
                val final = ev.str("text")?.takeIf { it.isNotBlank() }
                // the final answer replaces the streamed one; a text step equal to it is not shown twice
                val steps = if (final != null) t.steps.filterNot { it.kind == ChatStep.TEXT && it.text?.trim() == final.trim() } else t.steps
                t.copy(outcome = outcome, text = final ?: t.text, steps = steps, error = ev.str("error"),
                    errorCode = ev.str("error_code")?.takeIf { it.isNotBlank() }, risky = risky)
            }.copy(
                pending = emptyList(),
                files = if (files != null) files.associateBy { it.path } else s.files,
                status = if (s.status == "waiting_approval" || s.status == "running" || s.status == "queued") "idle" else s.status,
                // the prompt is over: nothing of the budget is in use any more
                budget = s.budget?.copy(promptLlmCalls = 0, promptElapsedS = 0.0),
                queuePosition = null, queueLength = null,
                // the run is over: the live line goes (the `activity idle` that follows says the same)
                activity = null,
                plan = decodePlan(ev["plan"])?.let { CodePlans.merge(s.plan, it) } ?: s.plan,
                auto = decodeAuto(ev["auto"]) ?: s.auto,
            )
        }
        "finished" -> s.copy(
            finished = CodeFinishResult(ev.str("action"), ev.str("branch"), ev.str("commit"), ev.str("pr_url")),
            status = if (ev.str("action") == "discard") "discarded" else "finished",
        )
        "engine_status" -> s.copy(engineStatus = ev.str("text"))
        "activity" -> s.copy(activity = CodeActivity.parse(ev, clock()))
        "context_usage" -> runCatching { BrainJson.decodeFromJsonElement(CodeContextUsage.serializer(), ev) }.getOrNull()
            ?.let { s.copy(contextUsage = it) } ?: s
        "plan" -> decodePlan(ev["plan"])?.let { s.copy(plan = CodePlans.merge(s.plan, it)) } ?: s
        "mode" -> s.copy(
            codeMode = ev.str("code_mode")?.takeIf { it in CodeMode.ALL } ?: s.codeMode,
            sessionMode = ev.str("session_mode") ?: ev.str("to") ?: s.sessionMode
        )
        "model" -> ev.str("model")?.takeIf { it.isNotBlank() }?.let { s.copy(model = it) } ?: s
        "permission_mode" -> ev.str("to")?.takeIf { it in LEGACY_PERMISSION_MODES }?.let { s.copy(permissionMode = it) } ?: s
        "checkpoint" -> s.copy(checkpoints = s.checkpoints.filterNot { it.task != null && it.task == ev.str("task") } +
            CodeCheckpoint(ev.str("task"), ev.str("commit"), ev.str("error")))
        else -> s
    }

    private fun decodePlan(e: kotlinx.serialization.json.JsonElement?): CodePlan? = (e as? JsonObject)?.let {
        runCatching { BrainJson.decodeFromJsonElement(CodePlan.serializer(), it) }.getOrNull()
    }

    private fun decodeAuto(e: kotlinx.serialization.json.JsonElement?): CodeAuto? = (e as? JsonObject)?.let {
        runCatching { BrainJson.decodeFromJsonElement(CodeAuto.serializer(), it) }.getOrNull()
    }

    private fun decodeRisky(o: JsonObject): CodeRiskyItem? =
        runCatching { BrainJson.decodeFromJsonElement(CodeRiskyItem.serializer(), o) }.getOrNull()

    private fun withLast(s: CodeLive, f: (CodeTurn) -> CodeTurn): CodeLive {
        val turns = if (s.turns.isEmpty()) listOf(CodeTurn()) else s.turns
        return s.copy(turns = turns.dropLast(1) + f(turns.last()))
    }

    private fun fileStat(o: JsonObject): CodeFileStat? {
        val path = o.str("path")?.takeIf { it.isNotBlank() } ?: return null
        return CodeFileStat(path, o.int("added"), o.int("removed"), o.str("status") ?: "modified")
    }

    private fun JsonObject.prim(k: String): JsonPrimitive? = this[k] as? JsonPrimitive
    private fun JsonObject.str(k: String): String? = prim(k)?.contentOrNull
    private fun JsonObject.int(k: String): Int? = prim(k)?.intOrNull
    private fun JsonObject.long(k: String): Long = prim(k)?.contentOrNull?.toDoubleOrNull()?.toLong() ?: 0L
    private fun JsonObject.double(k: String): Double? = prim(k)?.contentOrNull?.toDoubleOrNull()
    private fun JsonObject.bool(k: String): Boolean? = prim(k)?.booleanOrNull
}

// ── diff ────────────────────────────────────────────────────────────────────

enum class DiffKind { ADD, DEL, CONTEXT, HUNK, META }

data class DiffLine(val kind: DiffKind, val text: String, val oldNo: Int? = null, val newNo: Int? = null)

data class DiffFile(
    val path: String,
    val oldPath: String? = null,
    /** `added` | `modified` | `deleted` | `renamed`. */
    val status: String = "modified",
    val added: Int = 0,
    val removed: Int = 0,
    val binary: Boolean = false,
    val lines: List<DiffLine> = emptyList(),
    /** Lines left out of [lines] (a huge file). */
    val hidden: Int = 0,
)

/** Parser of a git unified diff (`git diff`, `--no-index` for new files). */
object DiffParser {
    const val MAX_LINES_PER_FILE = 3000
    private val HUNK = Regex("^@@ -(\\d+)(?:,\\d+)? \\+(\\d+)(?:,\\d+)? @@.*")

    fun parse(text: String): List<DiffFile> {
        val out = mutableListOf<DiffFile>()
        var cur: DiffFile? = null
        val lines = mutableListOf<DiffLine>()
        var hidden = 0
        var oldNo = 0
        var newNo = 0
        var inHunk = false

        fun flush() {
            cur?.let { out += it.copy(lines = lines.toList(), hidden = hidden) }
            lines.clear(); hidden = 0; inHunk = false
        }

        fun add(l: DiffLine) {
            if (lines.size < MAX_LINES_PER_FILE) lines += l else hidden++
        }

        for (raw in text.split('\n')) {
            val line = raw.removeSuffix("\r")
            if (line.startsWith("diff --git ")) {
                flush()
                val m = Regex("^diff --git a/(.+) b/(.+)$").find(line)
                cur = DiffFile(path = m?.groupValues?.get(2) ?: line.removePrefix("diff --git "), oldPath = m?.groupValues?.get(1))
                continue
            }
            val f = cur ?: continue
            if (!inHunk || line.startsWith("@@")) {
                when {
                    line.startsWith("new file mode") -> { cur = f.copy(status = "added"); continue }
                    line.startsWith("deleted file mode") -> { cur = f.copy(status = "deleted"); continue }
                    line.startsWith("rename from ") -> { cur = f.copy(status = "renamed", oldPath = line.removePrefix("rename from ")); continue }
                    line.startsWith("rename to ") -> { cur = f.copy(path = line.removePrefix("rename to ")); continue }
                    line.startsWith("Binary files ") -> { cur = f.copy(binary = true); continue }
                    line.startsWith("--- ") -> {
                        val p = line.removePrefix("--- ")
                        if (p == "/dev/null") cur = f.copy(status = "added")
                        continue
                    }
                    line.startsWith("+++ ") -> {
                        val p = line.removePrefix("+++ ")
                        cur = if (p == "/dev/null") f.copy(status = "deleted", path = f.oldPath ?: f.path)
                        else f.copy(path = p.removePrefix("b/"))
                        continue
                    }
                    line.startsWith("@@") -> {
                        val m = HUNK.find(line)
                        oldNo = m?.groupValues?.get(1)?.toIntOrNull() ?: 0
                        newNo = m?.groupValues?.get(2)?.toIntOrNull() ?: 0
                        inHunk = true
                        add(DiffLine(DiffKind.HUNK, line))
                        continue
                    }
                    !inHunk -> continue
                }
            }
            when {
                line.startsWith("+") -> { add(DiffLine(DiffKind.ADD, line.substring(1), newNo = newNo++)); cur = cur!!.copy(added = cur!!.added + 1) }
                line.startsWith("-") -> { add(DiffLine(DiffKind.DEL, line.substring(1), oldNo = oldNo++)); cur = cur!!.copy(removed = cur!!.removed + 1) }
                line.startsWith(" ") -> add(DiffLine(DiffKind.CONTEXT, line.substring(1), oldNo++, newNo++))
                line.startsWith("\\") -> add(DiffLine(DiffKind.META, line))
                line.isEmpty() -> Unit
                else -> add(DiffLine(DiffKind.META, line))
            }
        }
        flush()
        return out
    }
}

// ── approvals ───────────────────────────────────────────────────────────────

/** What the session view shows for one phone approval of the session. */
sealed interface CodeApprovalUi {
    /** The server has not linked the phone request yet. */
    data object Preparing : CodeApprovalUi

    /** Someone has to answer on the approver phone (this device cannot). */
    data class WaitingPhone(val approvalId: String, val expiresMillis: Long) : CodeApprovalUi

    /** This device is an approver: it can answer here, after the unlock. */
    data class CanDecide(val approvalId: String, val nonce: String, val expiresMillis: Long, val text: String) : CodeApprovalUi

    /** Already answered (or expired / cancelled). */
    data class Decided(val status: String) : CodeApprovalUi
}

object CodeApprovals {
    /** Session-level approvals (not a runner request id): the start of a direct session, the draft PR. */
    const val START = "start"
    const val PR = "pr"
    const val PUBLISH = "publish"
    /** A switch to Full-auto waiting for its approval (SPEC §25): the key brain-assist stores it under. */
    const val FULL_AUTO = "full_auto"
    /** Server access asked for this session (SPEC §27.9), same key as brain-assist. */
    const val HOST_ACCESS = "host_access"

    /**
     * [request] = `GET /v1/app/approvals/{id}`, or null when the token cannot
     * read it ([forbidden]: 403, this device is not an approver).
     */
    fun state(approvalId: String?, request: ApprovalRequest?, forbidden: Boolean, nowMillis: Long): CodeApprovalUi = when {
        approvalId == null -> CodeApprovalUi.Preparing
        request == null -> CodeApprovalUi.WaitingPhone(approvalId, 0)
        request.status != "pending" -> CodeApprovalUi.Decided(request.status)
        request.expiresMillis in 1..nowMillis -> CodeApprovalUi.Decided("expired")
        !forbidden && request.nonce != null -> CodeApprovalUi.CanDecide(approvalId, request.nonce!!, request.expiresMillis, request.text)
        else -> CodeApprovalUi.WaitingPhone(approvalId, request.expiresMillis)
    }
}

/** Display helpers of the Code screens. */
object CodeText {
    /** «12 s», «4 min», «3 h», «2 g» since [epochSeconds]. */
    fun ago(epochSeconds: Double, nowMillis: Long): Int = ((nowMillis / 1000.0 - epochSeconds).coerceAtLeast(0.0)).toInt()

    /** A slug the server accepts for "New project": lowercase letters, digits, dashes. */
    fun slug(raw: String): String = raw.trim().lowercase()
        .replace(Regex("[^a-z0-9]+"), "-").trim('-').take(63)

    fun validSlug(s: String): Boolean = Regex("^[a-z0-9][a-z0-9-]{0,62}$").matches(s)

    /** `owner`/`name` of a forge URL (https, ssh `git@host:o/r`, `.git`); blanks when unreadable. */
    fun ownerRepo(url: String?): Pair<String, String> {
        val u = url?.trim()?.removeSuffix("/")?.removeSuffix(".git") ?: return "" to ""
        val path = when {
            "://" in u -> u.substringAfter("://").substringAfter('/', "")
            ':' in u -> u.substringAfter(':')
            else -> ""
        }
        val parts = path.split('/').filter { it.isNotEmpty() }
        return if (parts.size >= 2) parts[parts.size - 2] to parts.last() else "" to ""
    }
}

// ── P3: errors, budget, paid models ─────────────────────────────────────────

/** The error codes of ERI Code P3 the app explains in the user's language (HTTP `error.code` and `done.error_code`). */
enum class CodeErrorKind {
    DISK_LOW, RUNNER_DOWN, NOT_CONFIGURED, STATE, MODEL, BUDGET_EXCEEDED, FORBIDDEN,
    ENGINE_EXIT, SANDBOX_NETWORK, SANDBOX_START, WORKSPACE_MISSING, RUNNER_RESTART,
    BUDGET_CALLS, BUDGET_WALL, STALL, LOOP, MODEL_ERROR,
    // session modes (SPEC §25.16)
    AUTO_CAP_WALL, AUTO_CAP_CALLS, AUTO_CAP_FAILURES, AUTO_CONFIRM, MODE_WORKSPACE, OPENSPEC_CONSENT,
    /** Ticket #42: `done.status == "paused"` — resumed by any message or «Riprendi». */
    AUTO_PAUSED_FAILURES,
    MODE_NOT_STRICTER, MODE_BUSY, PLAN_NONE, PLAN_FEEDBACK, PLAN_STATE, PLAN_BUSY,
    // work spaces (SPEC §55)
    SPACE_FORBIDDEN, PROJECT_REQUIRED, NOT_PRIMARY, MODE_WORK, PERSONAL_ONLY, MANAGE_FORBIDDEN, WORK_ONLY,
}

object CodeErrors {
    private val BY_CODE = mapOf(
        "code.disk_low" to CodeErrorKind.DISK_LOW,
        "disk.low" to CodeErrorKind.DISK_LOW,
        "code.runner_down" to CodeErrorKind.RUNNER_DOWN,
        "code.not_configured" to CodeErrorKind.NOT_CONFIGURED,
        "code.state" to CodeErrorKind.STATE,
        "code.model" to CodeErrorKind.MODEL,
        "code.budget_exceeded" to CodeErrorKind.BUDGET_EXCEEDED,
        "models.budget_exceeded" to CodeErrorKind.BUDGET_EXCEEDED,
        "code.forbidden" to CodeErrorKind.FORBIDDEN,
        "engine.exit" to CodeErrorKind.ENGINE_EXIT,
        "sandbox.network" to CodeErrorKind.SANDBOX_NETWORK,
        "sandbox.start" to CodeErrorKind.SANDBOX_START,
        "workspace.missing" to CodeErrorKind.WORKSPACE_MISSING,
        "runner.restart" to CodeErrorKind.RUNNER_RESTART,
        "budget.calls" to CodeErrorKind.BUDGET_CALLS,
        "budget.wall" to CodeErrorKind.BUDGET_WALL,
        "stall" to CodeErrorKind.STALL,
        "loop" to CodeErrorKind.LOOP,
        "model.error" to CodeErrorKind.MODEL_ERROR,
        "auto.cap_wall" to CodeErrorKind.AUTO_CAP_WALL,
        "auto.cap_calls" to CodeErrorKind.AUTO_CAP_CALLS,
        "auto.cap_failures" to CodeErrorKind.AUTO_CAP_FAILURES,
        "auto.paused_failures" to CodeErrorKind.AUTO_PAUSED_FAILURES,
        "code.auto_confirm" to CodeErrorKind.AUTO_CONFIRM,
        "code.mode_workspace" to CodeErrorKind.MODE_WORKSPACE,
        "code.openspec_consent" to CodeErrorKind.OPENSPEC_CONSENT,
        "code.mode_not_stricter" to CodeErrorKind.MODE_NOT_STRICTER,
        "code.mode_busy" to CodeErrorKind.MODE_BUSY,
        "code.plan_none" to CodeErrorKind.PLAN_NONE,
        "code.plan_feedback" to CodeErrorKind.PLAN_FEEDBACK,
        "code.plan_state" to CodeErrorKind.PLAN_STATE,
        "code.plan_busy" to CodeErrorKind.PLAN_BUSY,
        "code.space_forbidden" to CodeErrorKind.SPACE_FORBIDDEN,
        "code.project_required" to CodeErrorKind.PROJECT_REQUIRED,
        "code.not_primary" to CodeErrorKind.NOT_PRIMARY,
        "code.mode_work" to CodeErrorKind.MODE_WORK,
        "code.personal_only" to CodeErrorKind.PERSONAL_ONLY,
        "code.manage_forbidden" to CodeErrorKind.MANAGE_FORBIDDEN,
        "code.work_only" to CodeErrorKind.WORK_ONLY,
    )

    /** The known kind of [code]; null = unknown (show the server's message). */
    fun kindOf(code: String?): CodeErrorKind? = code?.trim()?.lowercase()?.let { BY_CODE[it] }

    /**
     * The error to show on a session: the last turn's `done.error_code` (live),
     * else the session's `error`. [message] is the server's text, for unknown codes.
     */
    data class Shown(val kind: CodeErrorKind?, val code: String?, val message: String, val resumable: Boolean)

    fun shown(session: CodeSession, live: CodeLive, active: Boolean): Shown? {
        if (active) return null
        val last = live.turns.lastOrNull()
        // the last prompt went well: an older failure is history
        if (last?.outcome == "ok") return null
        val liveFailed = last != null && last.outcome != null && last.outcome != "ok" && last.outcome != CodeReducer.CONTINUED
        val failed = if (liveFailed) last else null
        val code = failed?.errorCode ?: session.lastError?.code?.ifBlank { null }
        val message = failed?.error ?: session.lastError?.message.orEmpty()
        if (code == null && message.isBlank()) return null
        val resumable = session.resumable ||
            (failed != null && (failed.outcome == "interrupted" || failed.outcome == "paused" || code == "runner.restart"))
        return Shown(kindOf(code), code, message, resumable)
    }
}

/** The budget bar of a session: «LLM 12/60 · 3:10 / 20:00 · 45k token». */
data class CodeBudgetView(
    val llmCalls: Int,
    val maxLlmCalls: Int,
    val elapsedS: Double,
    val wallS: Double,
    val tokens: Long,
) {
    /** The fuller of the two limits, 0..1 (0 when no limit is known). */
    val fraction: Float get() {
        val a = if (maxLlmCalls > 0) llmCalls.toFloat() / maxLlmCalls else 0f
        val b = if (wallS > 0) (elapsedS / wallS).toFloat() else 0f
        return maxOf(a, b).coerceIn(0f, 1f)
    }

    companion object {
        /** The live `usage`/`budget` wins over the session object; null when there is no budget to show. */
        fun of(session: CodeSession, live: CodeLive): CodeBudgetView? {
            val b = live.budget ?: session.budget ?: return null
            if (b.maxLlmCalls <= 0 && b.wallS <= 0.0) return null
            val u = live.usage ?: session.usage
            return CodeBudgetView(b.promptLlmCalls, b.maxLlmCalls, b.promptElapsedS, b.wallS, (u?.input ?: 0) + (u?.output ?: 0))
        }
    }
}

/** The project context the agent got: the live `context` event, else the session's `memory`. */
fun codeContextOf(session: CodeSession, live: CodeLive): CodeMemory? = (live.context ?: session.memory)?.takeIf { !it.isEmpty }

/** The worktree is archived (parked) and will be restored by the next message. */
fun codeParked(session: CodeSession, live: CodeLive): Boolean = when (live.workspace) {
    "parked" -> true
    "restored" -> false
    else -> session.parked
}

/** Number formats of the Code and model screens, locale-independent where they are technical. */
object CodeFormat {
    /** «3:10», «1:02:05». */
    fun duration(seconds: Double): String {
        val t = seconds.coerceAtLeast(0.0).toLong()
        val h = t / 3600
        val m = (t % 3600) / 60
        val sec = t % 60
        return if (h > 0) "$h:${m.toString().padStart(2, '0')}:${sec.toString().padStart(2, '0')}" else "$m:${sec.toString().padStart(2, '0')}"
    }

    /** «850», «45k», «1.2M». */
    fun tokens(n: Long): String = when {
        n < 1000 -> n.toString()
        n < 1_000_000 -> "${(n + 500) / 1000}k"
        else -> {
            val tenths = (n + 50_000) / 100_000
            "${tenths / 10}.${tenths % 10}M"
        }
    }

    fun currencySymbol(currency: String?): String = when (currency?.uppercase()) {
        null, "", "USD" -> "$"
        "EUR" -> "€"
        "GBP" -> "£"
        else -> currency.uppercase()
    }

    /**
     * An amount with as many decimals as it needs to be readable: «0,012 $»,
     * «1,25 €». [decimalComma] = the user's locale writes 0,5 (Italian).
     */
    fun money(amount: Double, currency: String?, decimalComma: Boolean): String {
        val decimals = when {
            amount == 0.0 -> 2
            amount < 0.01 -> 4
            amount < 1 -> 3
            else -> 2
        }
        var scaled = kotlin.math.round(amount * pow10(decimals)).toLong()
        val neg = scaled < 0
        if (neg) scaled = -scaled
        val p = pow10(decimals).toLong()
        val int = scaled / p
        val frac = (scaled % p).toString().padStart(decimals, '0')
        val num = (if (neg) "-" else "") + int + (if (decimalComma) "," else ".") + frac
        return "$num ${currencySymbol(currency)}"
    }

    /** «3 $ / 15 $ per Mtok» parts: input and output price, or null when the model has no price. */
    fun pricePerMtok(cost: ModelCost?, decimalComma: Boolean): Pair<String, String>? {
        val i = cost?.inputPerMtok ?: return null
        val o = cost.outputPerMtok ?: return null
        return price(i, cost.currency, decimalComma) to price(o, cost.currency, decimalComma)
    }

    private fun price(v: Double, currency: String, decimalComma: Boolean): String {
        val whole = v == kotlin.math.floor(v)
        return if (whole) "${v.toLong()} ${currencySymbol(currency)}" else money(v, currency, decimalComma)
    }

    private fun pow10(n: Int): Double { var r = 1.0; repeat(n) { r *= 10 }; return r }
}

/** Paid API models in the pickers (Code «New session», the chat's model selector). */
object PaidModels {
    /** The models of [rows] usable for [role] (`executor` | `planner`), paid ones after the local ones. */
    fun forRole(rows: List<CodeModelInfo>, role: String): List<CodeModelInfo> =
        rows.filter { role in it.codeRoles }.sortedBy { if (it.paid) 1 else 0 }

    fun isPaid(rows: List<CodeModelInfo>, id: String?): Boolean = id != null && rows.any { it.id == id && it.paid }
}

// ── session modes (SPEC §25.16, superseded by the unified code_mode below) ─

/**
 * Unified code execution mode (SPEC §25): replaces the two-axis (sessionMode, permissionMode) system.
 * One of: `classic` · `plan` · `semi_auto` · `full_auto`.
 *
 * The app shows ONE picker (not session mode + permission mode). Internally:
 * - `session_mode` (classic | plan | task | auto) is now just the workflow workflow (classic|plan|task, never auto)
 * - `permission_mode` (ask|auto|plan|bypass) maps to auto/full_auto + strictness
 * - The unified `code_mode` encompasses both dimensions
 */
/**
 * What Semi-auto asks, by the runner's risk category ids (`code-runner/asklist.py` `ASK["semi_auto"]`, the system default; the person's
 * own policy can tighten it and relax what is not locked, `GET /v1/app/settings/approvals`). Kept in step by `SemiAutoPolicyTest`
 * and by the runner's `test_the_ask_list_of_semi_auto`. Reading, searching and inspecting are never a category: they never ask.
 */
object SemiAutoPolicy {
    val ASKS = setOf(
        "push_default", "force_push", "merge_default", "host_destructive", "host_unchecked", "host_boot", "host_protected_read", "host_protected_write",
        "exfil_unknown", "dependency", "host_service", "host_data", "host_move", "host_net_write", "host_file_write", "mcp_write",
    )

    /** Categories that never ask in Semi-auto: the session's own work and the reads on the network the owner knows. */
    val NEVER = setOf("local", "host_own", "host_own_rewrite", "net_read", "forge_read", "sandbox_local", "git_rewrite", "push_branch",
        "host_exec", "host_write", "mcp_code_write")
}

object CodeMode {
    const val CLASSIC = "classic"
    const val PLAN = "plan"
    const val SEMI_AUTO = "semi_auto"
    const val FULL_AUTO = "full_auto"

    /** In the order the picker shows them. */
    val ALL = listOf(CLASSIC, PLAN, SEMI_AUTO, FULL_AUTO)

    /** The modes where the agent acts without asking (except for server writes, merge, push to main). */
    val AUTO = setOf(SEMI_AUTO, FULL_AUTO)

    /**
     * Unify the old (sessionMode, permissionMode) pair into ONE code_mode.
     * Fallback order: codeMode if valid; else map old fields; else classic.
     *
     * Mapping rules (contract ticket #42):
     * - permission_mode: ask→classic, auto→semi_auto, plan→plan, bypass→full_auto
     * - session_mode + permission_mode: plan/task → plan; bypass → full_auto; auto (either) → semi_auto; else classic
     */
    fun of(liveCm: String?, sessionCm: String?, sessionSm: String?, permissionPm: String?): String {
        // Live mode event wins if valid
        if (liveCm != null && liveCm in ALL) return liveCm
        // Session code_mode (from runner) wins if valid
        if (sessionCm != null && sessionCm in ALL) return sessionCm

        // Map legacy fields
        val perm = permissionPm?.takeIf { it != "ask" }  // plan, auto, bypass, or null
        val sess = sessionSm?.takeIf { it in listOf("plan", "task", "auto") }  // plan, task, auto, or null

        return when {
            // Full-auto: only from permission bypass
            perm == "bypass" -> FULL_AUTO
            // Plan: permission plan, or session plan/task
            perm == "plan" || sess in listOf("plan", "task") -> PLAN
            // Semi-auto: permission auto (either field)
            perm == "auto" || sess == "auto" -> SEMI_AUTO
            // Default
            else -> CLASSIC
        }
    }

    /** Confirm needed when switching to a LOOSER mode: to auto and from not in auto, or to full_auto and from != full_auto. */
    fun needsConfirm(from: String, to: String): Boolean =
        (to in AUTO && from !in AUTO) || (to == FULL_AUTO && from != FULL_AUTO)
}

/** Plan states and the plan helpers of the «Piano» tab. */
object CodePlans {
    const val EXPLORING = "exploring"
    const val PROPOSED = "proposed"
    const val REVISING = "revising"
    const val APPROVED = "approved"
    const val APPLYING = "applying"
    const val BLOCKED = "blocked"
    const val VERIFYING = "verifying"
    const val ARCHIVED = "archived"
    const val FAILED = "failed"
    const val REJECTED = "rejected"

    /** The agent is working on the plan (no review possible). */
    fun working(state: String?): Boolean = state == EXPLORING || state == REVISING || state == APPROVED ||
        state == APPLYING || state == VERIFYING

    /** A summary (`done.plan`, no `tasks`) keeps the tasks already known. */
    fun merge(old: CodePlan?, new: CodePlan): CodePlan = if (new.tasks == null && old?.tasks != null) new.copy(tasks = old.tasks) else new

    /** done / total, 0..1 (0 when there are no tasks). */
    fun progress(p: CodePlan?): Float {
        if (p == null) return 0f
        val total = if (p.total > 0) p.total else p.tasks?.size ?: 0
        val done = if (p.total > 0) p.done else p.tasks?.count { it.done } ?: 0
        return if (total <= 0) 0f else (done.toFloat() / total).coerceIn(0f, 1f)
    }

    /** The tasks grouped by `section`, in the order they appear (null section = no heading). */
    fun sections(tasks: List<CodePlanTask>): List<Pair<String?, List<CodePlanTask>>> {
        val out = mutableListOf<Pair<String?, MutableList<CodePlanTask>>>()
        tasks.forEach { t ->
            val last = out.lastOrNull()
            if (last != null && last.first == t.section) last.second += t else out += t.section to mutableListOf(t)
        }
        return out
    }

    /** Approve / revise / reject are possible: Plan mode, plan proposed, nothing in flight. */
    fun canReview(codeMode: String?, plan: CodePlan?): Boolean = codeMode == CodeMode.PLAN && plan?.state == PROPOSED

    /** The review request; null when invalid (revise needs feedback). */
    fun review(action: String, feedback: String): io.github.enricof64.eri.shared.history.CodePlanReviewRequest? = when (action) {
        "approve", "reject" -> io.github.enricof64.eri.shared.history.CodePlanReviewRequest(action, "")
        "revise" -> feedback.trim().takeIf { it.isNotEmpty() }?.let { io.github.enricof64.eri.shared.history.CodePlanReviewRequest(action, it) }
        else -> null
    }
}

/** Auto mode's usage against its caps: «LLM 12/200 · 8/60 min · errori 1/5 · 14 auto». */
data class CodeAutoView(
    val calls: Int,
    val maxCalls: Int,
    val minutes: Int,
    val maxMinutes: Int,
    val failures: Int,
    val maxFailures: Int,
    val autoApproved: Int,
) {
    companion object {
        /** The live `done.auto` wins over the session's; null outside Auto mode (semi_auto/full_auto). */
        fun of(codeMode: String?, session: CodeSession, live: CodeLive): CodeAutoView? {
            if (codeMode !in CodeMode.AUTO) return null
            val a = live.auto ?: session.auto ?: return null
            return CodeAutoView(
                a.used.llmCalls, a.caps.llmCalls,
                (a.used.wallS / 60.0).toInt(), kotlin.math.ceil(a.caps.wallS / 60.0).toInt(),
                a.used.failures, a.caps.failures, a.used.autoApproved,
            )
        }
    }
}
