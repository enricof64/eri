// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeNotice
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.shared.history.CodeContextUsage
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.ui.components.ContextLevel
import io.github.enricof64.eri.ui.components.ContextRingMath
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The context ring and the compaction divider (events as code-runner sends them). */
@OptIn(ExperimentalCoroutinesApi::class)
class CodeContextRingTest {
    private fun ev(json: String): JsonObject = BrainJson.parseToJsonElement(json).jsonObject

    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    @Test fun reducerKeepsTheLastContextUsageAndTheCompactionDivider() {
        val s = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"user_message","text":"go"}"""),
            ev("""{"seq":2,"type":"context_usage","used":84000,"window":200000,"percent":42.0,"threshold":183616,"estimated":false,"compactions":0}"""),
            ev("""{"seq":3,"type":"step","step":{"id":"compaction-4","kind":"compaction","reason":"threshold","status":"running"}}"""),
        ))
        assertEquals(84000L, s.contextUsage?.used)
        assertTrue(s.compacting)
        val done = CodeReducer.applyAll(s, listOf(
            ev("""{"seq":4,"type":"step","step":{"id":"compaction-4","kind":"compaction","reason":"threshold","status":"ok","before":150000,"after":32000}}"""),
            ev("""{"seq":5,"type":"context_usage","used":32000,"window":200000,"percent":16.0,"estimated":true,"compactions":1,"last_compaction":{"reason":"threshold","before":150000,"after":32000,"ts":1.0}}"""),
            ev("""{"seq":6,"type":"something_new","x":1}"""),
        ))
        assertFalse(done.compacting)
        val cu = done.contextUsage!!
        assertTrue(cu.estimated)
        assertEquals(1, cu.compactions)
        assertEquals(150000L, cu.lastCompaction?.before)
        val rows = StepTimeline.rows(done.turns.last().steps)
        val row = assertIs<TimelineRow.Compaction>(rows.single())
        assertEquals("ok", row.status)
        assertEquals(150000L to 32000L, row.before to row.after)
    }

    @Test fun failedCompactionAndUnknownKindsAreTolerated() {
        val s = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"step","step":{"id":"c1","kind":"compaction","reason":"manual","status":"error","error":"Compaction failed: Already compacted","error_code":"compact.already"}}"""),
            ev("""{"seq":2,"type":"step","step":{"id":"x","kind":"future_kind","status":"ok"}}"""),
            ev("""{"seq":3,"type":"context_usage","window":"oops"}"""),
        ))
        val row = assertIs<TimelineRow.Compaction>(StepTimeline.rows(s.turns.single().steps).single())
        assertEquals("compact.already", row.errorCode)
        assertEquals("manual", row.reason)
        assertNull(s.contextUsage?.used)
    }

    @Test fun ringMath() {
        assertEquals("84k", ContextRingMath.tokens(84000))
        assertEquals("200k", ContextRingMath.tokens(200000))
        assertEquals("123k", ContextRingMath.tokens(122880))
        assertEquals("1.5k", ContextRingMath.tokens(1500))
        assertEquals("2k", ContextRingMath.tokens(2000))
        assertEquals("950", ContextRingMath.tokens(950))
        assertEquals("1.2M", ContextRingMath.tokens(1_200_000))
        assertEquals(ContextLevel.LOW, ContextRingMath.level(49.9))
        assertEquals(ContextLevel.MID, ContextRingMath.level(50.0))
        assertEquals(ContextLevel.MID, ContextRingMath.level(79.9))
        assertEquals(ContextLevel.HIGH, ContextRingMath.level(80.0))
        assertEquals(ContextLevel.LOW, ContextRingMath.level(null))
        assertEquals(1f, ContextRingMath.fraction(130.0))
        assertEquals(0f, ContextRingMath.fraction(null))
        assertEquals("42", ContextRingMath.percent(42.4))
        assertEquals("<1", ContextRingMath.percent(0.3))
        assertEquals(42.0, CodeContextUsage(used = 84000, window = 200000).pct)
        assertNull(CodeContextUsage(window = 200000).pct)
    }

    @Test fun sessionFieldIsTheFallbackAndCompactCallsTheApi() = runTest {
        val f = FakeCode()
        f.session = CodeSession(id = "s1", path = "demo-app", status = "idle", mode = "worktree",
            contextUsage = CodeContextUsage(used = 84000, window = 200000, percent = 42.0))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        val o = vm.state.value.open!!
        assertEquals(84000L, o.contextUsage?.used)
        assertTrue(o.canCompact)
        vm.compact()
        assertEquals(listOf("s1"), f.compacts)
        assertNull(vm.state.value.open!!.busy)
        // the live value wins once the stream sends one
        f.live.send(ev("""{"seq":1,"type":"context_usage","used":20,"window":200000,"percent":0.0,"estimated":true,"compactions":1}"""))
        assertEquals(20L, vm.state.value.open!!.contextUsage?.used)
        vm.home()
    }

    @Test fun compactRefusedIsANotice() = runTest {
        val f = FakeCode()
        f.session = CodeSession(id = "s1", path = "demo-app", status = "idle", mode = "worktree",
            contextUsage = CodeContextUsage(used = 500, window = 200000))
        f.compactRefusal = "session.busy"
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        vm.compact()
        assertEquals(listOf<CodeNotice>(CodeNotice.CompactRefused("session.busy")), notices.filterIsInstance<CodeNotice.CompactRefused>())
        assertTrue(f.compacts.isEmpty())
        job.cancel()
        vm.home()
    }

    @Test fun noRingNoCompactWhileRunningOrWithoutContext() = runTest {
        val f = FakeCode()       // status running
        f.session = f.session.copy(contextUsage = CodeContextUsage(used = 500, window = 200000))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        assertFalse(vm.state.value.open!!.canCompact)
        vm.compact()
        assertTrue(f.compacts.isEmpty())
        vm.home()
        f.session = f.session.copy(status = "idle", contextUsage = null)
        vm.open("s1")
        assertFalse(vm.state.value.open!!.canCompact)
        vm.home()
    }
}
