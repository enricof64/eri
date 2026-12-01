// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

import io.github.enricof64.eri.kanban.Board
import io.github.enricof64.eri.kanban.BoardBlocker
import io.github.enricof64.eri.kanban.BoardCan
import io.github.enricof64.eri.kanban.BoardCard
import io.github.enricof64.eri.kanban.BoardColumn
import io.github.enricof64.eri.kanban.BoardConflict
import io.github.enricof64.eri.kanban.BoardExecutor
import io.github.enricof64.eri.kanban.BoardProgress
import io.github.enricof64.eri.kanban.BoardRank
import io.github.enricof64.eri.kanban.BoardSource
import io.github.enricof64.eri.kanban.BoardUnavailable
import io.github.enricof64.eri.kanban.MoveResult
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/**
 * The agent's own board of ONE ERI Code session (SPEC §779) seen through the shared board component (§778.2).
 * The server (brain-assist, over the runner) owns the board; this only maps its JSON to the component's contract and
 * the component's moves to the closed op set. Nothing starts from a drag: a move reorders, or puts a blocked card back to
 * «To do»; running is the person's ▶ ([SessionBoardActions.run]).
 */
object SessionBoardColumns {
    /** The five fixed columns of §779.2 and the category the component knows them by. */
    val KEYS = listOf("todo" to "todo", "doing" to "active", "verify" to "review", "done" to "done", "blocked" to "blocked")
}

/** What the controls above the board need (not part of the shared contract). */
data class SessionBoardHeader(
    val rev: Int = 0,
    val state: String = "idle",
    val reviewEach: Boolean = false,
    val subagentsOn: Boolean = false,
    val subagentsCap: Int = 2,
    val running: String? = null,
    val models: List<SessionBoardModel> = emptyList(),
    val private: Boolean = false,
    /** The runner has the board's children (`CODE_SUBAGENTS`): parallel cards and the clean packet exist. */
    val children: Boolean = false,
    /** The cards being worked on now: the writer and any children, in board order. */
    val doing: List<Pair<String, Int>> = emptyList(),
)

data class SessionBoardModel(val id: String, val cloud: Boolean, val current: Boolean)

/** The detail of one card for its sheet. */
data class SessionBoardCard(
    val id: String, val n: Int, val title: String, val prompt: String, val column: String, val result: String,
    val blockedReason: String, val blockedText: String, val steps: List<String>, val files: List<String>,
    val executorModel: String?, val attempts: Int,
    /** A read-only card that may run beside another (F3), and a card that runs on a clean packet. */
    val parallelOk: Boolean = false, val clean: Boolean = false,
)

class SessionBoardSource(
    private val labels: Map<String, String>,
    private val fetch: suspend () -> JsonObject,
    private val send: suspend (rev: Int, ops: JsonArray) -> JsonObject,
    private val onHeader: (SessionBoardHeader, List<SessionBoardCard>) -> Unit = { _, _ -> },
) : BoardSource {
    private var rev = 0
    private var order: List<Pair<String, String>> = emptyList()          // card id to column, in board order

    private suspend fun <T> mapped(block: suspend () -> T): T = try { block() } catch (e: BrainApiException) {
        throw when {
            e.status == 404 && e.code == "board.disabled" -> BoardUnavailable(e.message)
            e.status == 404 || e.status == 405 || e.status == 503 -> BoardUnavailable(e.message)
            e.status == 409 || e.code == "board.stale" -> BoardConflict(e.message)
            else -> e
        }
    }

    override suspend fun board(since: String?, assignee: String?, query: String?): Board {
        val j = mapped { fetch() }
        val (board, header, cards) = parseBoard(j, labels)
        rev = header.rev
        order = cards.map { it.id to it.column }
        onHeader(header, cards)
        return board
    }

    override suspend fun move(cardId: String, status: String, before: String?, version: Int?): MoveResult {
        val from = order.firstOrNull { it.first == cardId }?.second
        val op = buildJsonObject {
            put("op", "move")
            put("card", cardId)
            when {
                from != status && from == "blocked" && status == "todo" -> put("column", "todo")
                from != status -> throw BoardConflict("a card moves between columns only by its buttons")
                before != null -> put("before", before)
                else -> {
                    val last = order.lastOrNull { it.second == status && it.first != cardId }?.first ?: throw BoardConflict("nothing to move after")
                    put("after", last)
                }
            }
        }
        mapped { send(rev, JsonArray(listOf(op))) }
        return MoveResult()
    }

    override suspend fun create(title: String, status: String) {
        mapped { send(rev, JsonArray(listOf(buildJsonObject { put("op", "add"); put("title", title.take(120)); put("prompt", title.take(8192)) }))) }
    }

    /** One op of the closed set (run, pause, skip, retry, approve, delegate…) from a button; same rules as a drag. */
    suspend fun op(op: JsonObject): JsonObject = mapped { send(rev, JsonArray(listOf(op))) }
}

/** `GET …/board` to the component's [Board], the header and the card details. Pure: the tests feed it a JSON. */
fun parseBoard(j: JsonObject, labels: Map<String, String>): Triple<Board, SessionBoardHeader, List<SessionBoardCard>> {
    fun str(o: JsonObject, k: String) = (o[k] as? JsonPrimitive)?.contentOrNull.orEmpty()
    val rawCards = (j["cards"] as? JsonArray).orEmpty().map { it.jsonObject }
    val orderIds = (j["order"] as? JsonArray)?.map { it.jsonPrimitive.content } ?: rawCards.map { str(it, "id") }
    val byId = rawCards.associateBy { str(it, "id") }
    val ordered = orderIds.mapNotNull { byId[it] }
    val ranks = BoardRank.spread(maxOf(ordered.size, 1))
    val columns = SessionBoardColumns.KEYS.map { (k, cat) -> BoardColumn(key = k, label = labels[k] ?: k, category = cat) }
    val cards = ordered.mapIndexed { i, c ->
        val ex = c["executor"] as? JsonObject
        val model = ex?.get("model")?.jsonPrimitive?.contentOrNull
        val blocked = c["blocked"] as? JsonObject
        BoardCard(
            id = str(c, "id"), ref = "#" + (c["n"]?.jsonPrimitive?.intOrNull ?: (i + 1)) + if (c["parallel_ok"]?.jsonPrimitive?.booleanOrNull == true) " ∥" else "", title = str(c, "title"), body = str(c, "prompt"),
            column = str(c, "column"), rank = ranks[i],
            priority = when (str(c, "priority")) { "high" -> "high"; "low" -> "low"; else -> "none" },
            executor = model?.let { BoardExecutor(kind = "model", label = it, state = "assigned") },
            blockedBy = if (blocked != null) listOf(BoardBlocker(ref = str(blocked, "reason"), open = true)) else emptyList(),
            hasPrompt = str(c, "prompt").isNotBlank(),
            updated = (c["attempts"]?.jsonPrimitive?.intOrNull ?: 0).toString() + str(c, "column"),
        )
    }
    val done = cards.count { it.column == "done" }
    val sub = j["subagents"] as? JsonObject
    val header = SessionBoardHeader(
        rev = j["rev"]?.jsonPrimitive?.intOrNull ?: 0, state = str(j, "state").ifEmpty { "idle" },
        reviewEach = j["review_each"]?.jsonPrimitive?.booleanOrNull ?: false,
        subagentsOn = sub?.get("on")?.jsonPrimitive?.booleanOrNull ?: false, subagentsCap = sub?.get("cap")?.jsonPrimitive?.intOrNull ?: 2,
        running = (j["running_card"] as? JsonPrimitive)?.contentOrNull,
        models = (j["models"] as? JsonArray).orEmpty().map { it.jsonObject }.map {
            SessionBoardModel(str(it, "id"), it["cloud"]?.jsonPrimitive?.booleanOrNull ?: false, it["current"]?.jsonPrimitive?.booleanOrNull ?: false)
        },
        private = j["private"]?.jsonPrimitive?.booleanOrNull ?: false,
        children = j["children"]?.jsonPrimitive?.booleanOrNull ?: false,
        doing = ordered.filter { str(it, "column") == "doing" }.map { str(it, "id") to (it["n"]?.jsonPrimitive?.intOrNull ?: 0) },
    )
    val details = ordered.map { c ->
        val blocked = c["blocked"] as? JsonObject
        SessionBoardCard(
            id = str(c, "id"), n = c["n"]?.jsonPrimitive?.intOrNull ?: 0, title = str(c, "title"), prompt = str(c, "prompt"),
            column = str(c, "column"), result = str(c, "result"), blockedReason = blocked?.let { str(it, "reason") }.orEmpty(),
            blockedText = blocked?.let { str(it, "text") }.orEmpty(),
            steps = (c["steps"] as? JsonArray).orEmpty().map { str(it.jsonObject, "text") },
            files = (c["files"] as? JsonArray).orEmpty().map { str(it.jsonObject, "path") },
            executorModel = (c["executor"] as? JsonObject)?.get("model")?.jsonPrimitive?.contentOrNull, attempts = c["attempts"]?.jsonPrimitive?.intOrNull ?: 0,
            parallelOk = c["parallel_ok"]?.jsonPrimitive?.booleanOrNull ?: false, clean = str(c, "context") == "clean",
        )
    }
    val board = Board(
        id = "session", scope = "session", rev = header.rev.toString(), columns = columns, cards = cards,
        can = BoardCan(edit = true, move = true, create = true, run = true), progress = BoardProgress(done, cards.size),
    )
    return Triple(board, header, details)
}

/** The ops of the buttons, named once so the screens and the tests agree. */
object SessionBoardOps {
    fun simple(op: String, vararg more: Pair<String, JsonElement>): JsonObject = buildJsonObject {
        put("op", op)
        for ((k, v) in more) put(k, v)
    }
    fun card(op: String, id: String, vararg more: Pair<String, JsonElement>) = simple(op, "card" to JsonPrimitive(id), *more)
    /** The read-only card that may run beside another (F3). */
    fun parallel(id: String, on: Boolean): JsonObject = card("edit", id, "parallel_ok" to JsonPrimitive(on))

    fun delegate(id: String, to: String?, confirm: Boolean, confirmSwap: Boolean, clean: Boolean = false): JsonObject = buildJsonObject {
        put("op", "delegate"); put("card", id); put("to", to ?: "session")
        if (clean) put("clean", true)
        if (confirm) put("confirm", true)
        if (confirmSwap) put("confirm_swap", true)
    }
    fun subagents(on: Boolean, cap: Int): JsonObject = simple("subagents", "on" to JsonPrimitive(on), "cap" to JsonPrimitive(cap))
}
