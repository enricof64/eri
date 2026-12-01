// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.kanban

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * The Kotlin side of the shared golden file (SPEC §778.2): `shared/board-golden/board.jsonl` is read by Python, JS and
 * this suite and must give the same `out`. JVM only (it reads a repository file); iOS shares the code, not this test.
 */
class BoardGoldenTest {
    private val cases: List<JsonObject> = run {
        val f = File("../../../../shared/board-golden/board.jsonl")
        assertTrue(f.isFile, "golden file expected at ${f.absolutePath}")
        f.readLines().filter { it.isNotBlank() }.map { Json.parseToJsonElement(it).jsonObject }
    }

    private fun str(e: JsonElement?): String? = (e as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content
    private fun card(o: JsonObject) = BoardCard(
        id = o["id"]!!.jsonPrimitive.content, rank = str(o["rank"]), updated = str(o["updated"]) ?: "",
    )

    private fun strings(a: JsonElement) = a.jsonArray.map { it.jsonPrimitive.content }

    @Test fun goldenFileIsComplete() {
        val fns = cases.map { it["fn"]!!.jsonPrimitive.content }.toSet()
        for (f in listOf("rank_between", "spread", "chain_front", "display_order", "plan_move", "reduce_delta", "columns"))
            assertTrue(f in fns, f)
    }

    @Test fun everyCaseMatches() {
        for ((i, c) in cases.withIndex()) {
            val fn = c["fn"]!!.jsonPrimitive.content
            val label = "#$i $fn ${str(c["name"]) ?: ""}"
            val isError = c["error"]?.jsonPrimitive?.boolean == true
            when (fn) {
                "rank_between" -> {
                    val run = { BoardRank.between(str(c["lo"]), str(c["hi"])) }
                    if (isError) assertFailsWith<BoardException>(label) { run() } else assertEquals(c["out"]!!.jsonPrimitive.content, run(), label)
                }
                "spread" -> assertEquals(strings(c["out"]!!), BoardRank.spread(c["n"]!!.jsonPrimitive.int), label)
                "chain_front" -> {
                    var hi: String? = c["start"]!!.jsonPrimitive.content
                    val seq = (0 until c["steps"]!!.jsonPrimitive.int).map { hi = BoardRank.between(null, hi); hi!! }
                    assertEquals(strings(c["out"]!!), seq, label)
                }
                "display_order" -> assertEquals(strings(c["out"]!!),
                    BoardRank.displayOrder(c["cards"]!!.jsonArray.map { card(it.jsonObject) }).map { it.id }, label)
                "plan_move" -> {
                    val run = { BoardRank.planMove(c["column"]!!.jsonArray.map { card(it.jsonObject) }, c["moving"]!!.jsonPrimitive.content, str(c["before"]), str(c["after"])) }
                    if (isError) assertFailsWith<BoardException>(label) { run() } else {
                        val out = c["out"]!!.jsonObject
                        val plan = run()
                        assertEquals(out["rank"]!!.jsonPrimitive.content, plan.rank, label)
                        assertEquals(out["rewrites"]!!.jsonObject.mapValues { it.value.jsonPrimitive.content }, plan.rewrites, label)
                    }
                }
                "reduce_delta" -> {
                    val held = c["cards"]!!.jsonArray.map { card(it.jsonObject) }.associateBy { it.id }
                    val d = c["delta"]!!.jsonObject
                    val delta = Board(
                        delta = true, cards = (d["cards"] as? JsonArray)?.map { card(it.jsonObject) } ?: emptyList(),
                        removed = (d["removed"] as? JsonArray)?.let(::strings) ?: emptyList(),
                        order = (d["order"] as? JsonArray)?.let(::strings),
                    )
                    val r = BoardRank.reduce(held, delta)
                    val out = c["out"]!!.jsonObject
                    assertEquals(strings(out["ids"]!!), r.cards.keys.sorted(), label)
                    assertEquals(out["ranks"]!!.jsonObject.mapValues { str(it.value) }, r.cards.mapValues { it.value.rank }.toSortedMap(), label)
                    assertEquals(out["resync"]!!.jsonPrimitive.boolean, r.resync, label)
                }
                "columns" -> {
                    // the server derives columns; the client must read them: parse the golden `out` as BoardColumn
                    val cols = Json { ignoreUnknownKeys = true }.decodeFromJsonElement(kotlinx.serialization.builtins.ListSerializer(BoardColumn.serializer()), c["out"]!!)
                    assertEquals(c["statuses"]!!.jsonArray.map { it.jsonObject["id"]!!.jsonPrimitive.content }, cols.map { it.key }, label)
                    assertEquals(listOf(false, false, true, false), cols.map { it.archived }, label)
                }
                else -> error("unknown golden fn $fn")
            }
        }
    }
}
