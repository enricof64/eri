package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ChatStep

/** One row of the condensed timeline above an answer (SPEC §23). */
sealed class TimelineRow {
    abstract val key: String

    data class Reasoning(override val key: String, val ms: Double, val text: String, val running: Boolean) : TimelineRow()

    /** Consecutive calls of the same tool, grouped: [calls] keeps each one. */
    data class Tool(override val key: String, val name: String, val calls: List<ChatStep>) : TimelineRow() {
        val count: Int get() = calls.size
        val error: Boolean get() = calls.any { it.status == "error" }
        val running: Boolean get() = calls.any { it.status == "running" }
    }

    data class Text(override val key: String, val text: String) : TimelineRow()

    data class Loop(override val key: String, val tool: String, val count: Int) : TimelineRow()

    /** ERI Code: one plan task («1.2 · text»), running / ok / error. */
    data class Task(override val key: String, val id: String, val text: String, val status: String,
                    val ms: Double? = null, val error: String? = null) : TimelineRow()

    /** ERI Code Auto mode: a workspace action approved without the phone. */
    data class AutoApproved(override val key: String, val tool: String, val args: String, val reason: String,
                            val readonly: Boolean = false) : TimelineRow()

    /** ERI Code (SPEC §138): «Internet consentito per questa sessione» ([on]) or revoked. */
    data class NetAccess(override val key: String, val on: Boolean) : TimelineRow()

    /** ERI Code: the person switched the permission mode («Modalità: Auto»). */
    data class PermissionMode(override val key: String, val mode: String) : TimelineRow()

    /** ERI Code (SPEC §125): the person changed the model («Modello: Qwen 3.8 27B · Ragiona · Alto»); [reasoning] null = none. */
    data class ModelChange(override val key: String, val text: String, val reasoning: String? = null) : TimelineRow()

    /** The agent condensed its context: a divider (running / ok with before→after / error). */
    data class Compaction(override val key: String, val status: String, val reason: String,
                          val before: Long? = null, val after: Long? = null,
                          val error: String? = null, val errorCode: String? = null) : TimelineRow()
}

/** A file ERI Code's agent shared (SPEC §137): downloaded from `/v1/code/sessions/{session}/shared/{fileId}`. */
data class SharedFile(val session: String, val fileId: String, val name: String, val size: Long?, val mime: String,
                      val note: String) {
    val isApk: Boolean get() = mime == APK_MIME || name.endsWith(".apk", ignoreCase = true)

    companion object {
        const val APK_MIME = "application/vnd.android.package-archive"
    }
}

/**
 * An ERI Code session started from the chat (SPEC §144): [state] is `approval` | `running` | `done` |
 * `failed` | `denied` | `expired` | `cancelled`; [session] empty until it exists, [url] its PR (https) or empty.
 */
data class CodeTask(val taskId: String, val state: String, val project: String, val task: String, val mode: String,
                    val session: String, val url: String) {
    val canOpen: Boolean get() = session.isNotEmpty()
}

/** What the steps pill says (redesign v1): see [StepTimeline.summary]. */
data class StepsSummary(val count: Int, val ms: Double, val running: Boolean, val reasoned: Boolean, val asked: Boolean) {
    /** "24 s" / "350 ms"; empty when no step has a duration. */
    val duration: String get() = if (ms >= 1000) "${kotlin.math.round(ms / 1000.0).toInt()} s" else StepTimeline.duration(ms)
}

/** What the line before the first word says (SPEC §123). */
enum class Waiting { THINKING, WORKING, WRITING }

/** Pure helpers of the step timeline: unit-tested without Android. */
object StepTimeline {
    private const val RUNNING = "running"

    /**
     * SPEC §123: «Sta ragionando…» only while a thought streams, or before any
     * step of a turn sent with reasoning on; after a step «Sto lavorando…»;
     * otherwise «Sta scrivendo…».
     */
    fun waiting(steps: List<ChatStep>, reasoning: Boolean): Waiting = when {
        steps.any { it.kind == ChatStep.REASONING && it.status == RUNNING } -> Waiting.THINKING
        steps.isNotEmpty() -> Waiting.WORKING
        reasoning -> Waiting.THINKING
        else -> Waiting.WRITING
    }

    private val KINDS = setOf(ChatStep.REASONING, ChatStep.TOOL, ChatStep.TEXT, ChatStep.LOOP, ChatStep.TASK, ChatStep.AUTO_APPROVED,
        ChatStep.COMPACTION, ChatStep.PERMISSION_MODE, ChatStep.MODEL, ChatStep.SHARED_FILE, ChatStep.NET_ACCESS,
        ChatStep.CODE_TASK)

    private val FILE_ID = Regex("^[0-9a-f]{12}$")
    private val SESSION_ID = Regex("^[A-Za-z0-9_-]{1,64}$")

    /**
     * SPEC §137: the files ERI Code's agent shared in these steps, in order, one
     * per file id. They are cards under the answer (with «Scarica»), not rows of
     * the collapsed timeline; a step without a valid session or file id is dropped.
     */
    fun sharedFiles(steps: List<ChatStep>): List<SharedFile> = steps
        .filter { it.kind == ChatStep.SHARED_FILE }
        .mapNotNull { s ->
            val fid = s.fileId.orEmpty()
            val sid = s.session.orEmpty()
            if (!FILE_ID.matches(fid) || !SESSION_ID.matches(sid)) null
            else SharedFile(sid, fid, s.name.orEmpty().ifBlank { fid }, s.size, s.mime.orEmpty(), s.note.orEmpty())
        }
        .distinctBy { it.fileId }

    private val TASK_ID = Regex("^[0-9a-f]{12}$")
    val CODE_TASK_STATES = setOf("approval", "running", "done", "failed", "denied", "expired", "cancelled")

    /**
     * SPEC §144: the ERI Code sessions started from the chat in these steps, one per task, as cards
     * under the answer (not rows of the timeline). A malformed step is dropped; a session id or a PR
     * link that is not well-formed is left out (same rules as the web).
     */
    fun codeTasks(steps: List<ChatStep>): List<CodeTask> = steps
        .filter { it.kind == ChatStep.CODE_TASK }
        .mapNotNull { s ->
            val tid = s.taskId.orEmpty()
            val st = s.state.orEmpty()
            if (!TASK_ID.matches(tid) || st !in CODE_TASK_STATES) null
            else CodeTask(tid, st, s.name.orEmpty(), s.text.orEmpty(), s.mode.orEmpty(),
                s.session.orEmpty().takeIf { SESSION_ID.matches(it) }.orEmpty(),
                s.url.orEmpty().takeIf { it.startsWith("https://") && it.none(Char::isWhitespace) }.orEmpty())
        }
        .distinctBy { it.taskId }

    /** "512 B", "84 KB", "12.3 MB", "1.20 GB"; empty when unknown (same as the web, SPEC §137). */
    fun bytes(n: Long?): String = when {
        n == null || n < 0 -> ""
        n < 1024 -> "$n B"
        n < 1024L * 1024 -> "${kotlin.math.round(n / 1024.0).toLong()} KB"
        n < 1024L * 1024 * 1024 -> "${fmt1(n / (1024.0 * 1024))} MB"
        else -> "${fmt2(n / (1024.0 * 1024 * 1024))} GB"
    }

    private fun fmt1(v: Double): String {
        val t = kotlin.math.round(v * 10).toLong()
        return "${t / 10}.${t % 10}"
    }

    private fun fmt2(v: Double): String {
        val t = kotlin.math.round(v * 100).toLong()
        return "${t / 100}.${(t % 100).toString().padStart(2, '0')}"
    }

    /** [list] with [step] added, or replacing the step with the same id. */
    fun apply(list: List<ChatStep>, step: ChatStep): List<ChatStep> {
        if (step.kind !in KINDS) return list
        val i = if (step.id.isNotEmpty()) list.indexOfFirst { it.id == step.id } else -1
        return if (i < 0) list + step else list.toMutableList().also { it[i] = step }
    }

    /**
     * `reasoning_delta` (SPEC §37.2): [delta] appended to the text of the
     * reasoning step [id] (an empty id = the last running one). A delta for a
     * step not seen yet starts it as running; a step already finished keeps
     * its final text (a late delta is dropped).
     */
    fun appendReasoning(list: List<ChatStep>, id: String, delta: String): List<ChatStep> {
        if (delta.isEmpty()) return list
        val i = if (id.isNotEmpty()) list.indexOfFirst { it.id == id }
            else list.indexOfLast { it.kind == ChatStep.REASONING && it.status == RUNNING }
        if (i < 0) {
            return if (id.isEmpty()) list else list + ChatStep(id = id, kind = ChatStep.REASONING, status = RUNNING, text = delta)
        }
        val s = list[i]
        if (s.kind != ChatStep.REASONING || (s.status != null && s.status != RUNNING)) return list
        return list.toMutableList().also { it[i] = s.copy(text = s.text.orEmpty() + delta) }
    }

    /** The latest non-empty line of a streaming thought: what the collapsed «Sta ragionando…» row shows. */
    fun lastLine(text: String): String =
        text.lineSequence().map { it.trim() }.lastOrNull { it.isNotEmpty() }.orEmpty()

    /**
     * Rows in order of occurrence; consecutive calls of one tool become one row with a count.
     * [reasoning] false = the user hid the reasoning block (SPEC §37.3): no reasoning rows.
     */
    fun rows(steps: List<ChatStep>, reasoning: Boolean = true): List<TimelineRow> {
        val out = mutableListOf<TimelineRow>()
        steps.forEachIndexed { i, s ->
            val key = s.id.ifEmpty { "#$i" }
            if (!reasoning && s.kind == ChatStep.REASONING) return@forEachIndexed
            when (s.kind) {
                ChatStep.TOOL -> {
                    val prev = out.lastOrNull()
                    val name = s.name.orEmpty()
                    if (prev is TimelineRow.Tool && prev.name == name) {
                        out[out.size - 1] = prev.copy(calls = prev.calls + s)
                    } else out += TimelineRow.Tool(key, name, listOf(s))
                }
                ChatStep.REASONING -> out += TimelineRow.Reasoning(key, s.ms ?: 0.0, s.text.orEmpty(), s.status == "running")
                ChatStep.TEXT -> s.text?.takeIf { it.isNotBlank() }?.let { out += TimelineRow.Text(key, it) }
                ChatStep.LOOP -> out += TimelineRow.Loop(key, s.tool.orEmpty(), s.count ?: 0)
                ChatStep.TASK -> out += TimelineRow.Task(key, s.name.orEmpty(), s.text.orEmpty(), s.status ?: "running", s.ms, s.error)
                ChatStep.AUTO_APPROVED -> out += TimelineRow.AutoApproved(key, s.name ?: s.tool.orEmpty(), s.args.orEmpty(), s.text.orEmpty(),
                    s.readonly == true)
                ChatStep.PERMISSION_MODE -> out += TimelineRow.PermissionMode(key, s.mode.orEmpty())
                ChatStep.NET_ACCESS -> out += TimelineRow.NetAccess(key, s.state == "on")
                ChatStep.MODEL -> out += TimelineRow.ModelChange(key, s.text?.takeIf { it.isNotBlank() } ?: s.name.orEmpty(),
                    s.mode?.takeIf { it.isNotBlank() })
                ChatStep.COMPACTION -> out += TimelineRow.Compaction(key, s.status ?: "running", s.reason ?: "threshold",
                    s.before, s.after, s.error, s.errorCode)
            }
        }
        return out
    }

    /**
     * The collapsed «N passaggi · 24 s» pill above an answer (redesign v1):
     * how many steps (each call counts), their total time, whether one is still
     * running, whether the answer reasoned (the «ragionato» meta of the header)
     * and whether it asked the user (`ask_user`, shown amber).
     */
    fun summary(steps: List<ChatStep>, reasoning: Boolean = true): StepsSummary {
        val shown = steps.filter { s ->
            s.kind != ChatStep.COMPACTION && s.kind != ChatStep.SHARED_FILE && s.kind != ChatStep.CODE_TASK &&
                (reasoning || s.kind != ChatStep.REASONING) &&
                (s.kind != ChatStep.TEXT || !s.text.isNullOrBlank())
        }
        return StepsSummary(
            count = shown.size,
            ms = shown.sumOf { it.ms ?: 0.0 },
            running = shown.any { it.status == RUNNING },
            reasoned = steps.any { it.kind == ChatStep.REASONING },
            asked = steps.any { it.kind == ChatStep.TOOL && it.name == ASK_USER },
        )
    }

    /** The tool that ends a turn with a question card (SPEC §22). */
    const val ASK_USER = "ask_user"

    /** Seconds for "thought for N s": at least 1. */
    fun seconds(ms: Double): Int = maxOf(1, kotlin.math.round(ms / 1000.0).toInt())

    /** "350 ms" / "1.2 s"; empty when unknown. */
    fun duration(ms: Double?): String = when {
        ms == null || ms <= 0 -> ""
        ms < 1000 -> "${ms.toInt()} ms"
        else -> "${(ms / 100).toInt() / 10.0} s"
    }

    /** A tool name people can read when no translation exists: `update_task` → "update task". */
    fun pretty(name: String): String = name.removePrefix("mcp__").replace(Regex("[_.-]+"), " ").trim()
}
