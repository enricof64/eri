// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ChatStep

/** All the reasoning of a turn behind ONE toggle (SPEC §312.5). */
data class ThinkingBlock(val rows: List<TimelineRow.Reasoning>, val count: Int, val ms: Double, val running: Boolean) {
    /** The streamed text of every thought, in order. */
    val text: String get() = rows.map { it.text.trim() }.filter { it.isNotEmpty() }.joinToString("\n\n")
}

/** The tool calls (and the other rows) behind ONE «N steps» row; [current] = the running step, for the live line. */
data class WorkBlock(val rows: List<TimelineRow>, val count: Int, val ms: Double, val running: Boolean, val current: CurrentStep?)

data class CurrentStep(val tool: String, val detail: String)

/** A tool's streamed `progress_list` (SPEC §312.5b), raw: parsed by the progress-list card. */
data class ProgressStep(val key: String, val display: kotlinx.serialization.json.JsonObject)

/**
 * How a turn is laid out (SPEC §312.5), a 1:1 port of the web's `timelineModel`. Position decides, not meaning: the interim text
 * (written before a tool call) is normal message text shown inline in order; reasoning is ONE collapsed «Thinking» toggle; the
 * tool calls are ONE compact «N steps» row (live: the current step), consecutive calls of one tool as «Name (16)». The final
 * answer is not a step: the caller draws it below, prominent. A reload feeds the same stored steps, so history looks like live.
 */
data class TurnTimeline(
    val texts: List<TimelineRow.Text>,
    val thinking: ThinkingBlock?,
    val work: WorkBlock?,
    val progress: List<ProgressStep>,
) {
    companion object {
        private val NOT_WORK = setOf(ChatStep.TEXT, ChatStep.REASONING, ChatStep.COMPACTION, ChatStep.SHARED_FILE, ChatStep.CODE_TASK,
            ChatStep.PERMISSION_MODE, ChatStep.MODEL, ChatStep.NET_ACCESS)

        val EMPTY = TurnTimeline(emptyList(), null, null, emptyList())

        /** [showThinking] false = the person hid the reasoning (SPEC §37.3): no thinking block. */
        fun of(steps: List<ChatStep>, totalMs: Double? = null, showThinking: Boolean = true): TurnTimeline {
            if (steps.isEmpty()) return EMPTY
            val rows = StepTimeline.rows(steps, reasoning = true)
            val texts = rows.filterIsInstance<TimelineRow.Text>()
            val reasoning = if (showThinking) rows.filterIsInstance<TimelineRow.Reasoning>() else emptyList()
            val work = rows.filter { it !is TimelineRow.Text && it !is TimelineRow.Reasoning }
            val real = steps.filter { it.kind in StepTimelineKinds.ALL && it.kind !in NOT_WORK }
            val running = real.lastOrNull { it.status == "running" }
            val ms = totalMs?.takeIf { it > 0 } ?: real.sumOf { it.ms ?: 0.0 }
            val progress = steps.filter { it.kind == ChatStep.TOOL && it.display?.get("type")?.let { t -> (t as? kotlinx.serialization.json.JsonPrimitive)?.content } == "progress_list" }
                .map { ProgressStep(it.id, it.display!!) }
            return TurnTimeline(
                texts = texts,
                thinking = if (reasoning.isEmpty()) null else ThinkingBlock(reasoning, reasoning.size, reasoning.sumOf { it.ms }, reasoning.any { it.running }),
                work = if (work.isNotEmpty() || real.isNotEmpty()) WorkBlock(work, real.size, ms, running != null,
                    running?.let { CurrentStep(it.name.orEmpty(), it.detail?.takeIf { d -> d.isNotBlank() } ?: StepTimeline.argsHint(it.args)) }) else null,
                progress = progress,
            )
        }
    }
}

/** The step kinds the timeline knows (the same set as [StepTimeline]'s). */
internal object StepTimelineKinds {
    val ALL = setOf(ChatStep.REASONING, ChatStep.TOOL, ChatStep.TEXT, ChatStep.LOOP, ChatStep.TASK, ChatStep.AUTO_APPROVED,
        ChatStep.COMPACTION, ChatStep.PERMISSION_MODE, ChatStep.MODEL, ChatStep.SHARED_FILE, ChatStep.NET_ACCESS, ChatStep.CODE_TASK)
}
