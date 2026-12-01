// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.kanban

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest

@OptIn(ExperimentalCoroutinesApi::class)
class BoardControllerTest {
    private fun card(id: String, column: String, rank: String? = null, v: Int = 1, updated: String = "2026-11-30T10:00:00+00:00") =
        BoardCard(id = id, ref = id.uppercase(), title = "Scheda $id", column = column, rank = rank, version = v, updated = updated)

    private val cols = listOf(BoardColumn("todo", "To do"), BoardColumn("doing", "In progress"), BoardColumn("gone", "Cancelled", archived = true))

    private class Fake(var board: Board) : BoardSource {
        val moves = mutableListOf<List<Any?>>()
        var failMove: Exception? = null
        val deltas = mutableListOf<String?>()
        override suspend fun board(since: String?, assignee: String?, query: String?): Board { deltas += since; return board }
        override suspend fun move(cardId: String, status: String, before: String?, version: Int?): MoveResult {
            moves += listOf(cardId, status, before, version)
            failMove?.let { throw it }
            return MoveResult("V")
        }
        override suspend fun create(title: String, status: String) { moves += listOf("create", title, status) }
    }

    private fun ctl(f: Fake, scope: TestScope) = BoardController(f, scope)

    private fun full(cards: List<BoardCard>, can: BoardCan = BoardCan(move = true, create = true)) =
        Board(id = "p", rev = "2026-11-30T10:00:00+00:00", columns = cols, cards = cards, can = can, progress = BoardProgress(1, 4))

    @Test fun loadsAndGroupsAndPicksTheFirstNonEmptyColumn() = runTest {
        val f = Fake(full(listOf(card("b", "doing"), card("a", "doing"))))
        val c = ctl(f, this); c.start(); advanceUntilIdle()
        val s = c.state.value
        assertEquals("doing", s.active)
        assertEquals(listOf("a", "b"), s.grouped().getValue("doing").map { it.id })   // unranked: same stamp, by id
        assertEquals(50, BoardProgress(2, 4).percent)
    }

    @Test fun aMoveIsOptimisticThenOneCallWithTheVersionNoAgent() = runTest {
        val f = Fake(full(listOf(card("a", "todo", v = 3), card("b", "doing"))))
        val c = ctl(f, this); c.start(); advanceUntilIdle()
        c.move("a", "doing", before = "b")
        assertEquals("doing", c.state.value.cards.getValue("a").column)       // before the server answered
        advanceUntilIdle()
        assertEquals(listOf<Any?>("a", "doing", "b", 3), f.moves.single())
    }

    @Test fun aReorderInTheSameColumnSendsNoVersion() = runTest {
        val f = Fake(full(listOf(card("a", "todo", "1"), card("b", "todo", "2"))))
        val c = ctl(f, this); c.start(); advanceUntilIdle()
        c.move("b", "todo", before = "a"); advanceUntilIdle()
        assertNull(f.moves.single()[3])
    }

    @Test fun aConflictRestoresTheBoardAndSaysSo() = runTest {
        val f = Fake(full(listOf(card("a", "todo"), card("b", "doing"))))
        f.failMove = BoardConflict()
        val c = ctl(f, this); c.start(); advanceUntilIdle()
        c.move("a", "doing"); advanceUntilIdle()
        assertEquals("todo", c.state.value.cards.getValue("a").column)
        assertEquals(BoardNotice.Conflict, c.state.value.notice)
        c.noticeShown(); assertNull(c.state.value.notice)
    }

    @Test fun aReadOnlyBoardMovesNothing() = runTest {
        val f = Fake(full(listOf(card("a", "todo")), BoardCan()))
        val c = ctl(f, this); c.start(); advanceUntilIdle()
        c.move("a", "doing"); advanceUntilIdle()
        assertTrue(f.moves.isEmpty())
    }

    @Test fun pollAppliesADeltaAndDropsWhatLeftTheOrder() = runTest {
        val f = Fake(full(listOf(card("a", "todo"), card("b", "todo"))))
        val c = ctl(f, this); c.start(); advanceUntilIdle()
        f.board = Board(delta = true, rev = "2026-11-30T10:05:00+00:00", columns = cols, can = BoardCan(move = true),
            cards = listOf(card("a", "doing", "5", updated = "2026-11-30T10:05:00+00:00")), order = listOf("a"))
        c.poll(); advanceUntilIdle()
        val s = c.state.value
        assertEquals(setOf("a"), s.cards.keys)
        assertEquals("doing", s.cards.getValue("a").column)
        assertEquals("2026-11-30T10:00:00+00:00", f.deltas.last())   // asked since the previous rev
    }

    @Test fun anUnknownIdInTheOrderForcesAFullReload() = runTest {
        val f = Fake(full(listOf(card("a", "todo"))))
        val c = ctl(f, this); c.start(); advanceUntilIdle()
        val before = f.deltas.size
        f.board = Board(delta = true, rev = "2026-11-30T10:05:00+00:00", columns = cols, order = listOf("a", "zzz"))
        c.poll(); advanceUntilIdle()
        assertTrue(f.deltas.size >= before + 2 && f.deltas.last() == null, "poll, then a full reload")
    }

    @Test fun unavailableServerIsReported() = runTest {
        val src = object : BoardSource {
            override suspend fun board(since: String?, assignee: String?, query: String?): Board = throw BoardUnavailable()
            override suspend fun move(cardId: String, status: String, before: String?, version: Int?) = MoveResult()
            override suspend fun create(title: String, status: String) {}
        }
        val c = BoardController(src, this); c.start(); advanceUntilIdle()
        assertTrue(c.state.value.unavailable && !c.state.value.loading)
    }
}
