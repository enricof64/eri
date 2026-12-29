// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ChatStep

/**
 * What the consult card of one `consult_agent` step shows: the specialist's name, its state, the
 * call it is on, its tool calls and its own reasoning. Pure: the screen only draws it.
 */
data class ConsultCardModel(
    val agent: String,
    val state: State,
    /** Elapsed time in ms: running = now - start (when known), finished = the step's own duration. */
    val elapsedMs: Double?,
    /** The specialist's tool calls, oldest first. */
    val calls: List<ChatStep>,
    /** The call it is on now (running) or the last one, as «name args»; empty when none yet. */
    val current: String,
    /** The specialist's reasoning, trimmed ("" when it streamed none). */
    val think: String,
    /** The question the specialist asked back while [state] is WAITING ("" otherwise). */
    val question: String = "",
    /** A consult that continues an open specialist session (shows «Continued» until its first call). */
    val resumed: Boolean = false,
    /** The first lines of the finished answer ("" while it works, waits or failed, and on older servers). */
    val answerHead: String = "",
    /** Why the agent was asked, only a value this app knows; otherwise null. */
    val why: Why? = null,
) {
    enum class Why { KEYWORD, MODEL_CHOICE, USER_PICKED }

    enum class State { RUNNING, WAITING, DONE, FAILED }

    /** The panel has something to show (a tool call or a thought). */
    val canOpen: Boolean get() = calls.isNotEmpty() || think.isNotBlank()

    /** The live list under the one-line header: the last [n] calls. */
    fun recent(n: Int = 4): List<ChatStep> = calls.takeLast(n)

    companion object {
        fun of(step: ChatStep, nowMs: Long, label: (String) -> String = { it }): ConsultCardModel {
            val running = step.status == "running"
            val question = step.waiting.orEmpty().trim()
            val state = when {
                running -> State.RUNNING
                step.status == "error" -> State.FAILED
                question.isNotEmpty() -> State.WAITING
                else -> State.DONE
            }
            val calls = step.sub.filter { !it.name.isNullOrBlank() }
            val last = calls.lastOrNull { it.status == "running" } ?: calls.lastOrNull()
            val current = last?.let { listOfNotNull(label(it.name.orEmpty()), it.args?.takeIf { a -> a.isNotBlank() }).joinToString(" ") }.orEmpty()
            val elapsed = if (running) step.at?.takeIf { it > 0 }?.let { (nowMs - it).coerceAtLeast(0L).toDouble() } else step.ms
            return ConsultCardModel(step.agent.orEmpty().ifBlank { "?" }, state, elapsed, calls, current, step.think.orEmpty().trim(),
                if (state == State.WAITING) question else "", step.resumed == true,
                if (state == State.DONE) step.answerHead.orEmpty().trim().take(300) else "",
                when (step.why) { "keyword" -> Why.KEYWORD; "model_choice" -> Why.MODEL_CHOICE; "user_picked" -> Why.USER_PICKED; else -> null })
        }
    }
}

/**
 * The summary of several consults of one turn (asked in parallel): how many are in each state, and the state of
 * the group as a whole (the most urgent one: running, then waiting for the person, then failed, else done).
 */
data class ConsultGroupModel(val running: Int, val waiting: Int, val failed: Int, val done: Int) {
    val count: Int get() = running + waiting + failed + done
    val state: ConsultCardModel.State
        get() = when {
            running > 0 -> ConsultCardModel.State.RUNNING
            waiting > 0 -> ConsultCardModel.State.WAITING
            failed > 0 -> ConsultCardModel.State.FAILED
            else -> ConsultCardModel.State.DONE
        }

    companion object {
        fun of(steps: List<ChatStep>, nowMs: Long): ConsultGroupModel {
            val states = steps.map { ConsultCardModel.of(it, nowMs).state }
            return ConsultGroupModel(
                states.count { it == ConsultCardModel.State.RUNNING }, states.count { it == ConsultCardModel.State.WAITING },
                states.count { it == ConsultCardModel.State.FAILED }, states.count { it == ConsultCardModel.State.DONE },
            )
        }
    }
}
