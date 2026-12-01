// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.ActivityFmt
import io.github.enricof64.eri.chat.code.CodeActivity
import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.QueriPixels
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only (SPEC §90).
private fun ev(json: String): JsonObject = BrainJson.parseToJsonElement(json).jsonObject

class CodeActivityTest {
    private val realClock = CodeReducer.clock

    @BeforeTest fun pinClock() { CodeReducer.clock = { 100_000L } }
    @AfterTest fun restoreClock() { CodeReducer.clock = realClock }

    @Test fun theLatestActivityIsKeptWithItsNumbers() {
        val s = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"user_message","text":"Fix the login"}"""),
            ev("""{"seq":2,"type":"activity","phase":"prefill","elapsed_ms":2500,
                "llm":{"model":"eri-high","upstream":"qwen-27b","prefill":{"done":6000,"total":10000,"rate":1000,"estimated":true},
                       "slots":{"busy":1,"total":2},"last":{"prompt":15000,"cached":14000,"completion":190,"ttft_ms":3400,"tps":59.4}}}"""),
        ))
        val a = s.activity!!
        assertEquals(CodeActivity.PREFILL, a.phase)
        assertEquals(6000L, a.llm?.prefillDone)
        assertTrue(a.llm!!.prefillEstimated)
        assertEquals(2, a.llm?.slotsTotal)
        assertEquals(14000L, a.llm?.last?.cached)
        // the time in the phase goes on with the phone's clock, from what the server said
        assertEquals(2500L, a.elapsedAt(100_000L))
        assertEquals(5500L, a.elapsedAt(103_000L))
        assertTrue(a.modelWorking)
    }

    @Test fun queueAheadAndRetryAreRead() {
        val q = CodeReducer.apply(CodeLive(), ev("""{"seq":3,"type":"activity","phase":"queued","position":2,"length":2,
            "ahead":[{"kind":"code","own":false,"state":"running"},{"kind":"code","own":true,"state":"queued","title":"Docs"}]}""")).activity!!
        assertEquals(2, q.position)
        assertEquals(listOf(false, true), q.ahead.map { it.own })
        assertNull(q.ahead[0].title)
        val r = CodeReducer.apply(CodeLive(), ev("""{"seq":4,"type":"activity","phase":"retrying","attempt":1,"max":3,"delay_ms":4000,"error":"502"}""")).activity!!
        assertEquals(3, r.maxAttempts)
        assertEquals(4000L, r.delayMs)
    }

    @Test fun idleAndDoneClearTheLine() {
        val busy = CodeReducer.apply(CodeLive(), ev("""{"seq":5,"type":"activity","phase":"tool","tool":"bash","args":"pytest -q"}"""))
        assertEquals("bash", busy.activity?.tool)
        assertNull(CodeReducer.apply(busy, ev("""{"seq":6,"type":"activity","phase":"idle"}""")).activity)
        assertNull(CodeReducer.apply(busy, ev("""{"seq":6,"type":"done","status":"ok","text":"ok"}""")).activity)
        // a replayed (older) activity is ignored like any event
        assertEquals("bash", CodeReducer.apply(busy, ev("""{"seq":5,"type":"activity","phase":"idle"}""")).activity?.tool)
    }

    @Test fun numbersReadLikeATerminal() {
        assertEquals("950", ActivityFmt.tokens(950))
        assertEquals("1.2k", ActivityFmt.tokens(1234))
        assertEquals("15k", ActivityFmt.tokens(15098))
        assertEquals("1.2M", ActivityFmt.tokens(1_200_000))
        assertEquals("0.4 s", ActivityFmt.duration(400))
        assertEquals("12 s", ActivityFmt.duration(12_300))
        assertEquals("1:15", ActivityFmt.duration(75_000))
        assertEquals("1:01:40", ActivityFmt.duration(3_700_000))
        assertEquals("64 tok/s", ActivityFmt.rate(64.4))
        assertEquals("7.5 tok/s", ActivityFmt.rate(7.46))
    }

    @Test fun queriIsTheApprovedGrid() {
        assertEquals(25, QueriPixels.SIZE)
        assertEquals(25, QueriPixels.rows.size)
        assertTrue(QueriPixels.rows.all { it.length == 25 * 6 })
        // the eye (black) and the beak (orange) are where the approved image has them
        assertEquals(0xFF000000.toInt(), QueriPixels.color(9, 6))
        assertNull(QueriPixels.color(0, 0))
    }

    // SPEC §195: a ten-minute reasoning shows what it is working on, not just «thinking».
    @Test fun theHeadlinesOfALongReasoningAreKeptTheNewestFour() {
        val s = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"activity","phase":"thinking","elapsed_ms":9000,
                "llm":{"model":"eri-high","think_tokens":4200,"tps":21.0,
                       "lines":["The user wants a retry","Read sync/client.py first","","The bug is in the loop","Add a helper","Run the suite"]}}"""),
        ))
        val l = s.activity!!.llm!!
        assertEquals(listOf("Read sync/client.py first", "The bug is in the loop", "Add a helper", "Run the suite"), l.lines)
        assertEquals(4200, l.thinkTokens)
    }

    @Test fun noHeadlinesIsAnEmptyList() {
        val s = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"activity","phase":"thinking","elapsed_ms":1000,"llm":{"think_tokens":10}}"""),
        ))
        assertTrue(s.activity!!.llm!!.lines.isEmpty())
    }
}
