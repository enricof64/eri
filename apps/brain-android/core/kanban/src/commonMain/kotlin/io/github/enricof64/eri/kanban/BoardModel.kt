// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.kanban

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// ERI Board contract (SPEC §778.2): JSON shapes, additive; unknown keys are ignored (lenient Json), so an older
// client keeps working when the server adds a field.

@Serializable
data class BoardColumn(
    val key: String,
    val label: String = "",
    val category: String = "",
    /** A `cancelled` workflow status: the screens fold it into a collapsed strip. */
    val archived: Boolean = false,
    val wip: Int? = null,
)

@Serializable
data class BoardPerson(val id: String = "", val name: String = "")

@Serializable
data class BoardExecutor(val kind: String = "eri", val label: String = "ERI", val state: String = "")

@Serializable
data class BoardBlocker(val ref: String = "", val open: Boolean = false)

@Serializable
data class BoardChildren(val done: Int = 0, val total: Int = 0)

@Serializable
data class BoardLink(val kind: String = "", val ref: String = "")

@Serializable
data class BoardCard(
    val id: String,
    val ref: String = "",
    val title: String = "",
    val body: String = "",
    val column: String = "",
    val rank: String? = null,
    val priority: String = "none",
    val labels: List<String> = emptyList(),
    val due: String? = null,
    val assignee: BoardPerson? = null,
    val executor: BoardExecutor? = null,
    @SerialName("blocked_by") val blockedBy: List<BoardBlocker> = emptyList(),
    val children: BoardChildren = BoardChildren(),
    val links: List<BoardLink> = emptyList(),
    val version: Int = 0,
    /** ISO instant of the last change; the reducer's stamp (a rank-only move does not change [version]). */
    val updated: String = "",
    @SerialName("has_prompt") val hasPrompt: Boolean = false,
)

@Serializable
data class BoardCan(
    val edit: Boolean = false,
    val move: Boolean = false,
    val create: Boolean = false,
    val close: Boolean = false,
    val assign: Boolean = false,
    val run: Boolean = false,
)

@Serializable
data class BoardProgress(val done: Int = 0, val total: Int = 0) {
    val percent: Int get() = if (total == 0) 0 else kotlin.math.round(100.0 * done / total).toInt().coerceIn(0, 100)
}

@Serializable
data class BoardProjectRef(val id: String = "", val key: String? = null, val name: String? = null)

/** `GET …/board`. With `since`, [delta] is true and [cards] only holds the changed ones. */
@Serializable
data class Board(
    val id: String = "",
    val scope: String = "project",
    val rev: String = "",
    val delta: Boolean = false,
    val project: BoardProjectRef = BoardProjectRef(),
    val columns: List<BoardColumn> = emptyList(),
    val cards: List<BoardCard> = emptyList(),
    val removed: List<String> = emptyList(),
    /** Every live card id (delta only): ids not in it are dropped, an unknown one forces a resync. */
    val order: List<String>? = null,
    val can: BoardCan = BoardCan(),
    val progress: BoardProgress = BoardProgress(),
)

/** `POST …/tickets/{ref}/move` answer: the rank written and the other cards' ranks rewritten. */
@Serializable
data class MoveResult(val rank: String = "", val rewrites: Map<String, String> = emptyMap())
