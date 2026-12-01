// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.kanban

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What a screen gives the board: the three calls of §778.3. The board never knows the network. */
interface BoardSource {
    suspend fun board(since: String?, assignee: String?, query: String?): Board
    /** One atomic call: the status and the place in the column. [version] only when the status changes. */
    suspend fun move(cardId: String, status: String, before: String?, version: Int?): MoveResult
    suspend fun create(title: String, status: String)
}

/** The card changed meanwhile (409) or its neighbours moved (422 board.rank): the board reloads, nothing is lost. */
class BoardConflict(message: String = "conflict") : RuntimeException(message)

/** The server has no board (older, or the migration is not applied): the screen shows its own view. */
class BoardUnavailable(message: String = "unavailable") : RuntimeException(message)

data class BoardUiState(
    val loading: Boolean = true,
    val unavailable: Boolean = false,
    val error: String? = null,
    /** A one-shot notice (conflict, failed write); the screen shows it and calls [BoardController.noticeShown]. */
    val notice: BoardNotice? = null,
    val columns: List<BoardColumn> = emptyList(),
    val cards: Map<String, BoardCard> = emptyMap(),
    val can: BoardCan = BoardCan(),
    val progress: BoardProgress = BoardProgress(),
    val mine: Boolean = false,
    val query: String = "",
    /** The column a phone shows. */
    val active: String = "",
    val rev: String = "",
) {
    /** `{column key: cards}` in display order, for every column of the workflow. */
    fun grouped(): Map<String, List<BoardCard>> {
        val by = LinkedHashMap<String, MutableList<BoardCard>>()
        for (col in columns) by[col.key] = mutableListOf()
        for (c in cards.values) by.getOrPut(c.column) { mutableListOf() }.add(c)
        return by.mapValues { BoardRank.displayOrder(it.value) }
    }
}

enum class BoardNotice { Conflict, Failed }

/**
 * The state holder of one board. Polls through [poll] (the screen calls it every few seconds while visible), applies a
 * move optimistically and lets the server decide: on any error the previous state comes back and a full reload follows.
 */
class BoardController(private val source: BoardSource, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow(BoardUiState())
    val state: StateFlow<BoardUiState> = _state
    private var busy = false

    fun start() { scope.launch { reload() } }

    private fun firstColumn(s: BoardUiState): String {
        val by = s.grouped()
        val vis = s.columns.filter { !it.archived }
        return (vis.firstOrNull { by[it.key].orEmpty().isNotEmpty() } ?: vis.firstOrNull())?.key.orEmpty()
    }

    /** A full load (also the answer to a conflict or a filter change). */
    suspend fun reload() {
        val s = _state.value
        try {
            val b = source.board(null, if (s.mine) "me" else null, s.query.takeIf { it.isNotBlank() })
            _state.update {
                val next = it.copy(loading = false, unavailable = false, error = null, columns = b.columns,
                    cards = b.cards.associateBy { c -> c.id }, can = b.can, progress = b.progress, rev = b.rev)
                next.copy(active = if (next.columns.any { c -> c.key == next.active && !c.archived }) next.active else firstColumn(next))
            }
        } catch (e: BoardUnavailable) {
            _state.update { it.copy(loading = false, unavailable = true) }
        } catch (e: Exception) {
            _state.update { it.copy(loading = false, error = e.message ?: "error") }
        }
    }

    /** The cheap refresh: only what changed since [BoardUiState.rev]; a full reload when the server says so. */
    suspend fun poll() {
        val s = _state.value
        if (busy || s.loading || s.unavailable) return
        if (s.rev.isEmpty()) { reload(); return }       // an empty board has no rev yet: a card made elsewhere must still show up
        try {
            val d = source.board(s.rev, if (s.mine) "me" else null, s.query.takeIf { it.isNotBlank() })
            if (!d.delta) { reload(); return }
            val r = BoardRank.reduce(s.cards, d)
            if (r.resync) { reload(); return }
            _state.update { it.copy(cards = r.cards, columns = d.columns, can = d.can, progress = d.progress, rev = d.rev.ifEmpty { it.rev }) }
        } catch (e: Exception) {
            // the next poll tries again
        }
    }

    fun pick(column: String) = _state.update { it.copy(active = column) }
    fun noticeShown() = _state.update { it.copy(notice = null) }
    fun setMine(on: Boolean) { _state.update { it.copy(mine = on) }; scope.launch { reload() } }
    fun setQuery(q: String) { _state.update { it.copy(query = q) }; scope.launch { reload() } }

    /** Move [cardId] to [status], just above [before] (null = the end of the column). */
    fun move(cardId: String, status: String, before: String? = null) {
        val s = _state.value
        val card = s.cards[cardId] ?: return
        if (busy) return                                // one move at a time: the next drop waits for the answer
        if (!s.can.move || (card.column == status && before == null && s.grouped()[status]?.lastOrNull()?.id == cardId)) return
        val plan = try {
            BoardRank.planMove(s.cards.values.filter { it.column == status }, cardId, before, null)
        } catch (e: BoardException) { return }
        val snapshot = s.cards
        val moved = snapshot.toMutableMap()
        for ((id, r) in plan.rewrites) moved[id]?.let { moved[id] = it.copy(rank = r) }
        moved[cardId] = card.copy(column = status, rank = plan.rank)
        _state.update { it.copy(cards = moved) }
        busy = true
        scope.launch {
            try {
                source.move(cardId, status, before, if (card.column != status) card.version else null)
            } catch (e: BoardConflict) {
                _state.update { it.copy(cards = snapshot, notice = BoardNotice.Conflict) }
            } catch (e: Exception) {
                _state.update { it.copy(cards = snapshot, notice = BoardNotice.Failed) }
            } finally { busy = false }
            reload()
        }
    }

    fun create(title: String, status: String) {
        val t = title.trim()
        if (t.isEmpty() || !_state.value.can.create) return
        scope.launch {
            try { source.create(t, status) } catch (e: Exception) { _state.update { it.copy(notice = BoardNotice.Failed) } }
            reload()
        }
    }
}
