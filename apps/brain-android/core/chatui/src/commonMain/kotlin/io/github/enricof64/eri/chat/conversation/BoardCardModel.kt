// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.BoardSnapshot

/**
 * The boards of the open chat (SPEC §915): the latest snapshot of each, by board id, and when this phone got it (a
 * running card's elapsed time ticks from there, with no clock of the server's to compare against).
 */
data class BoardUi(
    val snapshots: Map<String, BoardSnapshot> = emptyMap(),
    val receivedAt: Map<String, Long> = emptyMap(),
) {
    companion object {
        /** [next] replaces the stored snapshot only when its `rev` is at least as high (events can arrive out of order). */
        fun received(ui: BoardUi, next: BoardSnapshot, nowMs: Long): BoardUi {
            val prev = ui.snapshots[next.id]
            if (next.id.isBlank() || (prev != null && next.rev < prev.rev)) return ui
            return BoardUi(ui.snapshots + (next.id to next), ui.receivedAt + (next.id to nowMs))
        }

        /** The boards that may still change (their snapshot is not final). */
        fun live(ui: BoardUi): List<String> = ui.snapshots.values.filter { it.state in LIVE }.map { it.id }

        val LIVE = setOf("planning", "running", "synthesizing")
    }
}

/**
 * What the board card shows (pure, like [ConsultCardModel]): the headline, one row per card with its state as text,
 * the elapsed time, the one-line result, and which controls are offered.
 */
data class BoardCardModel(
    val id: String,
    val state: String,
    val live: Boolean,
    val done: Int,
    val total: Int,
    val running: Int,
    val failed: Int,
    val cards: List<Row>,
    val canStopAll: Boolean,
    val canStart: Boolean,
) {
    enum class View { TODO, DOING, WAITING, DONE, BLOCKED }

    /**
     * The approval a card asked: still to answer in the chat, how it ended (from the chat's own `approval_outcome` entries),
     * or UNKNOWN (not pending and no outcome entry known: never claims an answer that nobody gave).
     */
    enum class Approval { NONE, PENDING, DONE, FAILED, DENIED, EXPIRED, CANCELLED, UNKNOWN }

    data class Row(
        val id: String,
        val n: Int,
        val title: String,
        val view: View,
        /** The specialist's name when an agent answers the card ("" = the conversation's own model). */
        val agent: String,
        val elapsedMs: Long?,
        /** The card's running clock: its elapsed time keeps growing while true. */
        val ticking: Boolean,
        /** The one-line result, or "" . */
        val short: String,
        val errorCode: String?,
        val errorText: String,
        val approval: Approval,
        val canStop: Boolean,
    )

    companion object {
        /**
         * [receivedAtMs] = when [snap] came to this phone, [nowMs] the clock; [pending] = ids of the approval cards the
         * person still has to answer in this chat; [outcomes] = approval id -> how it ended (`done`, `failed`, `denied`,
         * `expired`, `cancelled`), read from the chat's `approval_outcome` entries.
         */
        fun of(snap: BoardSnapshot, nowMs: Long, receivedAtMs: Long = nowMs, pending: Set<String> = emptySet(),
               outcomes: Map<String, String> = emptyMap()): BoardCardModel {
            val live = snap.state in BoardUi.LIVE
            val rows = snap.cards.map { c ->
                val doing = c.state == "doing"
                val running = doing && !c.waiting
                val base = (c.elapsedS.coerceAtLeast(0.0) * 1000).toLong()
                val elapsed = when {
                    running -> base + (nowMs - receivedAtMs).coerceAtLeast(0L)
                    base > 0 -> base
                    else -> null
                }
                val view = when {
                    doing && c.waiting -> View.WAITING
                    doing -> View.DOING
                    c.state == "done" -> View.DONE
                    c.state == "blocked" -> View.BLOCKED
                    else -> View.TODO
                }
                val approval = when {
                    c.approvals.isEmpty() -> Approval.NONE
                    c.approvals.any { it in pending } -> Approval.PENDING
                    else -> when (c.approvals.firstNotNullOfOrNull { outcomes[it] }) {
                        "done" -> Approval.DONE
                        "failed" -> Approval.FAILED
                        "denied" -> Approval.DENIED
                        "expired" -> Approval.EXPIRED
                        "cancelled" -> Approval.CANCELLED
                        else -> Approval.UNKNOWN
                    }
                }
                Row(
                    id = c.id, n = c.n, title = c.title, view = view, agent = c.executor?.takeIf { it.kind == "agent" }?.agent.orEmpty(),
                    elapsedMs = elapsed, ticking = running, short = c.resultShort.trim(),
                    errorCode = c.error?.code, errorText = c.error?.text.orEmpty(), approval = approval,
                    canStop = live && snap.state != "synthesizing" && (c.state == "todo" || doing),
                )
            }
            return BoardCardModel(
                id = snap.id, state = snap.state, live = live,
                done = if (snap.done > 0) snap.done else rows.count { it.view == View.DONE },
                total = if (snap.total > 0) snap.total else rows.size,
                running = rows.count { it.view == View.DOING }, failed = rows.count { it.view == View.BLOCKED },
                cards = rows, canStopAll = live && snap.state != "synthesizing", canStart = snap.state == "planning",
            )
        }

        /** Open while the board works, one line once it ended; the person's own choice wins. */
        fun isOpen(model: BoardCardModel, byHand: Boolean?): Boolean = byHand ?: model.live
    }
}
