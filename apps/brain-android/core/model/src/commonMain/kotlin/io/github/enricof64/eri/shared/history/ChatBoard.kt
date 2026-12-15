// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * The chat board of SPEC §915: the cards of a multi-question message. This is the server's compact snapshot
 * (`public_board`: no prompts, no full results), the same one in the `conversation_updated` event of reason
 * `board_update` and in `GET /v1/app/tasks-bg/{id}` (field `board`). A client draws the snapshot with the highest [rev].
 */
@Serializable
data class BoardSnapshot(
    val id: String = "",
    val rev: Int = 0,
    /** `planning` | `running` | `synthesizing` | `done` | `stopped`. */
    val state: String = "running",
    /** `model` | `person`. */
    val source: String? = null,
    val done: Int = 0,
    val total: Int = 0,
    val limits: BoardLimits? = null,
    val cards: List<BoardCardState> = emptyList(),
)

@Serializable
data class BoardLimits(val cards: Int = 0, val parallel: Int = 0)

@Serializable
data class BoardCardState(
    val id: String,
    val n: Int = 0,
    val title: String = "",
    /** `todo` | `doing` | `done` | `blocked`. */
    val state: String = "todo",
    /** `doing` but waiting for a free place. */
    val waiting: Boolean = false,
    val executor: BoardExecutor? = null,
    @SerialName("result_short") val resultShort: String = "",
    val error: BoardCardError? = null,
    /** Seconds worked; for a running card up to the moment the server built the snapshot. */
    @SerialName("elapsed_s") val elapsedS: Double = 0.0,
    val attempts: Int = 0,
    /** Ids of the approval cards this card's turn asked (they show in the chat as Approve/Deny). */
    val approvals: List<String> = emptyList(),
)

@Serializable
data class BoardExecutor(val kind: String = "model", val agent: String? = null)

@Serializable
data class BoardCardError(val code: String = "failed", val text: String = "")

/** `GET /v1/app/tasks-bg/{id}` (and the answers of the board's stop / start): only what the board card needs. */
@Serializable
data class BoardTask(
    val id: String = "",
    val status: String = "",
    val board: BoardSnapshot? = null,
)
