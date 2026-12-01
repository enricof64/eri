// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.SessionBoardOps
import io.github.enricof64.eri.chat.code.SessionBoardSource
import io.github.enricof64.eri.chat.code.parseBoard
import io.github.enricof64.eri.kanban.BoardConflict
import io.github.enricof64.eri.kanban.BoardUnavailable
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The session board (SPEC §779) through the shared board component: the mapping and the closed op set. */
class SessionBoardTest {
    private val labels = mapOf("todo" to "To do", "doing" to "Doing", "verify" to "Verifying", "done" to "Done", "blocked" to "Blocked")

    private val json = """
    {"type":"board","rev":7,"state":"paused","running_card":null,"review_each":true,
     "subagents":{"on":true,"cap":2},"private":false,
     "models":[{"id":"main-m","cloud":false,"current":true},{"id":"cloud-m","cloud":true,"current":false}],
     "order":["c2","c1","c3"],
     "cards":[
      {"id":"c1","n":1,"title":"Schema","prompt":"write it","column":"done","priority":"high","result":"ok","blocked":null,"attempts":1,
       "steps":[{"t":1,"text":"edit a.py"}],"files":[{"path":"a.py","op":"edit"}],"executor":{"kind":"session","where":"here"}},
      {"id":"c2","n":2,"title":"Handler","prompt":"p","column":"blocked","priority":"normal","result":"","attempts":2,
       "blocked":{"reason":"failed","text":"2 tests failed"},"steps":[],"files":[],"executor":{"kind":"model","model":"cloud-m","where":"api"}},
      {"id":"c3","n":3,"title":"Docs","prompt":"d","column":"todo","priority":"low","result":"","blocked":null,"attempts":0,"steps":[],"files":[],"executor":{"kind":"session","where":"here"}}]}
    """.trimIndent()

    private fun obj(s: String) = Json.parseToJsonElement(s).jsonObject

    @Test fun theBoardMapsToTheSharedContractInBoardOrder() {
        val (board, header, details) = parseBoard(obj(json), labels)
        assertEquals(listOf("todo", "doing", "verify", "done", "blocked"), board.columns.map { it.key })
        assertEquals(listOf("To do", "Doing", "Verifying", "Done", "Blocked"), board.columns.map { it.label })
        assertEquals(listOf("c2", "c1", "c3"), board.cards.map { it.id })            // the order of `order`, not of `cards`
        assertEquals(board.cards.map { it.rank }, board.cards.map { it.rank }.sortedBy { it })    // increasing ranks
        assertEquals("#2", board.cards[0].ref)
        assertEquals("high", board.cards[1].priority)
        assertEquals(listOf("failed"), board.cards[0].blockedBy.map { it.ref })
        assertEquals("cloud-m", board.cards[0].executor?.label)
        assertEquals(1, board.progress.done); assertEquals(3, board.progress.total)
        assertEquals(7, header.rev); assertEquals("paused", header.state); assertTrue(header.reviewEach)
        assertTrue(header.subagentsOn); assertEquals(2, header.subagentsCap)
        assertEquals(listOf(false, true), header.models.map { it.cloud })
        assertEquals("2 tests failed", details.first { it.id == "c2" }.blockedText)
        assertEquals(listOf("edit a.py"), details.first { it.id == "c1" }.steps)
    }

    private class Sent { val calls = mutableListOf<Pair<Int, JsonArray>>() }

    private fun source(sent: Sent, fail: BrainApiException? = null) = SessionBoardSource(
        labels, { fail?.let { throw it }; obj(json) },
        { rev, ops -> fail?.let { throw it }; sent.calls += rev to ops; JsonObject(emptyMap()) },
    )

    @Test fun reorderingInsideAColumnUsesBeforeOrAfter() = runTest {
        val sent = Sent(); val s = source(sent)
        s.board(null, null, null)
        s.move("c3", "todo", before = "c2", version = null).let { }
        val op = sent.calls.single().second[0].jsonObject
        assertEquals(7, sent.calls.single().first)
        assertEquals("move", op["op"]!!.jsonPrimitive.content); assertEquals("c3", op["card"]!!.jsonPrimitive.content)
        assertEquals("c2", op["before"]!!.jsonPrimitive.content)
    }

    @Test fun aDragBetweenColumnsNeverStartsAnything() = runTest {
        val sent = Sent(); val s = source(sent)
        s.board(null, null, null)
        assertFailsWith<BoardConflict> { s.move("c3", "doing", before = null, version = null) }         // todo to doing: only the ▶ does that
        assertFailsWith<BoardConflict> { s.move("c1", "todo", before = null, version = null) }          // done to todo: no
        s.move("c2", "todo", before = null, version = null)                                             // blocked to todo is «Riprova» without a note
        assertEquals("todo", sent.calls.single().second[0].jsonObject["column"]!!.jsonPrimitive.content)
    }

    @Test fun staleAndDisabledMapToTheComponentsErrors() = runTest {
        assertFailsWith<BoardConflict> { source(Sent(), BrainApiException(409, "board.stale", "changed")).board(null, null, null) }
        assertFailsWith<BoardUnavailable> { source(Sent(), BrainApiException(404, "board.disabled", "off")).board(null, null, null) }
    }

    @Test fun quickAddIsAnAddOp() = runTest {
        val sent = Sent(); val s = source(sent)
        s.board(null, null, null)
        s.create("Write the docs", "todo")
        assertEquals("add", sent.calls.single().second[0].jsonObject["op"]!!.jsonPrimitive.content)
    }

    @Test fun severalDoingCardsAndTheParallelFlagShow() {
        val j = obj("""{"rev":2,"state":"running","children":true,"order":["a","b","c"],"cards":[
          {"id":"a","n":1,"title":"Write","prompt":"p","column":"doing","executor":{"kind":"session"}},
          {"id":"b","n":2,"title":"Read","prompt":"p","column":"doing","parallel_ok":true,"context":"clean","executor":{"kind":"model","model":"cloud-m"}},
          {"id":"c","n":3,"title":"Next","prompt":"p","column":"todo","parallel_ok":true}]}""")
        val (board, header, details) = parseBoard(j, labels)
        assertTrue(header.children)
        assertEquals(listOf("a" to 1, "b" to 2), header.doing)                       // the writer and one child, each with its own stop
        assertEquals(listOf("#1", "#2 ∥", "#3 ∥"), board.cards.map { it.ref })
        assertEquals(listOf(false, true, true), details.map { it.parallelOk })
        assertEquals(listOf(false, true, false), details.map { it.clean })
        assertEquals(2, board.cards.count { it.column == "doing" })
    }

    @Test fun parallelAndCleanAreOpsOfTheClosedSet() {
        assertEquals("""{"op":"edit","card":"c3","parallel_ok":true}""", SessionBoardOps.parallel("c3", true).toString())
        assertEquals("""{"op":"delegate","card":"c3","to":"cloud-m","clean":true,"confirm":true}""",
            SessionBoardOps.delegate("c3", "cloud-m", confirm = true, confirmSwap = false, clean = true).toString())
    }

    @Test fun theButtonsSpeakTheClosedOpSet() {
        assertEquals("""{"op":"run"}""", SessionBoardOps.simple("run").toString())
        assertEquals("""{"op":"retry","card":"c2"}""", SessionBoardOps.card("retry", "c2").toString())
        assertEquals("""{"op":"subagents","on":true,"cap":2}""", SessionBoardOps.subagents(true, 2).toString())
        val d = SessionBoardOps.delegate("c3", "cloud-m", confirm = true, confirmSwap = false)
        assertEquals("""{"op":"delegate","card":"c3","to":"cloud-m","confirm":true}""", d.toString())
        assertEquals("session", SessionBoardOps.delegate("c3", null, false, false)["to"]!!.jsonPrimitive.content)
        assertNull(SessionBoardOps.delegate("c3", null, false, false)["confirm"])
    }
}
