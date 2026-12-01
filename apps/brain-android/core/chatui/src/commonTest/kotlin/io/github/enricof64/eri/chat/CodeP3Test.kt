// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeBudgetView
import io.github.enricof64.eri.chat.code.CodeErrorKind
import io.github.enricof64.eri.chat.code.CodeErrors
import io.github.enricof64.eri.chat.code.CodeFormat
import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.NewSessionForm
import io.github.enricof64.eri.chat.code.PaidModels
import io.github.enricof64.eri.chat.code.codeContextOf
import io.github.enricof64.eri.chat.code.codeParked
import io.github.enricof64.eri.shared.history.CodeBudget
import io.github.enricof64.eri.shared.history.CodeMemory
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.ModelCost
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.
private fun ev(json: String): JsonObject = BrainJson.parseToJsonElement(json).jsonObject
private fun session(json: String): CodeSession = BrainJson.decodeFromString(CodeSession.serializer(), json)

class CodeP3ReducerTest {
    @Test fun queuedStatusKeepsPositionAndLength() {
        val s = CodeReducer.apply(CodeLive(), ev("""{"seq":1,"type":"status","status":"queued","position":2,"length":3}"""))
        assertEquals("queued", s.status)
        assertEquals(2, s.queuePosition)
        assertEquals(3, s.queueLength)
        // an older server: no length
        val old = CodeReducer.apply(CodeLive(), ev("""{"seq":1,"type":"status","status":"queued","position":1}"""))
        assertNull(old.queueLength)
    }

    @Test fun usageCarriesTheBudgetOfThePrompt() {
        val s = CodeReducer.apply(CodeLive(), ev("""{"seq":4,"type":"usage","llm_calls":12,"input":40000,"output":5000,"cache_read":100,
            "prompt_llm_calls":12,"prompt_elapsed_s":190.4,"budget":{"wall_s":1200,"max_llm_calls":60}}"""))
        assertEquals(12, s.usage?.llmCalls)
        val b = assertNotNull(s.budget)
        assertEquals(60, b.maxLlmCalls)
        assertEquals(1200.0, b.wallS)
        assertEquals(12, b.promptLlmCalls)
        assertEquals(190.4, b.promptElapsedS)
        // a later usage without the budget object keeps the limits
        val next = CodeReducer.apply(s, ev("""{"seq":5,"type":"usage","llm_calls":13,"prompt_llm_calls":13,"prompt_elapsed_s":200}"""))
        assertEquals(60, next.budget?.maxLlmCalls)
        assertEquals(13, next.budget?.promptLlmCalls)
        // P2 usage (no budget at all): nothing invented
        val p2 = CodeReducer.apply(CodeLive(), ev("""{"seq":1,"type":"usage","llm_calls":3,"input":1,"output":2,"cache_read":0}"""))
        assertNull(p2.budget)
    }

    @Test fun contextAndWorkspaceEvents() {
        var s = CodeReducer.apply(CodeLive(), ev("""{"seq":1,"type":"context","sessions":2,"graph":true,"lessons":1,"doc":false,"chars":5400}"""))
        assertEquals(CodeMemory(2, true, 1, false, 5400), s.context)
        s = CodeReducer.apply(s, ev("""{"seq":2,"type":"workspace","state":"parked"}"""))
        assertEquals("parked", s.workspace)
        assertTrue(codeParked(CodeSession("s1"), s))
        s = CodeReducer.apply(s, ev("""{"seq":3,"type":"workspace","state":"restored"}"""))
        assertFalse(codeParked(CodeSession("s1", parked = true), s), "the live event wins over a stale session")
        assertTrue(codeParked(CodeSession("s1", parked = true), CodeLive()))
    }

    @Test fun doneKeepsTheErrorCodeAndClearsThePromptBudget() {
        val s = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"user_message","text":"Do it","delivery":"prompt"}"""),
            ev("""{"seq":2,"type":"status","status":"running"}"""),
            ev("""{"seq":3,"type":"usage","llm_calls":5,"prompt_llm_calls":5,"prompt_elapsed_s":30,"budget":{"wall_s":600,"max_llm_calls":40}}"""),
            ev("""{"seq":4,"type":"done","status":"interrupted","text":"","error":"runner restarted","error_code":"runner.restart"}"""),
        ))
        val t = s.turns.single()
        assertEquals("interrupted", t.outcome)
        assertEquals("runner.restart", t.errorCode)
        assertEquals(0, s.budget?.promptLlmCalls)
        assertEquals(40, s.budget?.maxLlmCalls)
        val shown = assertNotNull(CodeErrors.shown(CodeSession("s1"), s, active = false))
        assertEquals(CodeErrorKind.RUNNER_RESTART, shown.kind)
        assertTrue(shown.resumable)
    }
}

class CodeP3ErrorsTest {
    @Test fun everyContractCodeHasAKind() {
        val http = mapOf(
            "code.disk_low" to CodeErrorKind.DISK_LOW, "code.runner_down" to CodeErrorKind.RUNNER_DOWN,
            "code.not_configured" to CodeErrorKind.NOT_CONFIGURED, "code.state" to CodeErrorKind.STATE,
            "code.model" to CodeErrorKind.MODEL, "code.budget_exceeded" to CodeErrorKind.BUDGET_EXCEEDED,
            "code.forbidden" to CodeErrorKind.FORBIDDEN, "models.budget_exceeded" to CodeErrorKind.BUDGET_EXCEEDED,
        )
        val done = mapOf(
            "engine.exit" to CodeErrorKind.ENGINE_EXIT, "sandbox.network" to CodeErrorKind.SANDBOX_NETWORK,
            "sandbox.start" to CodeErrorKind.SANDBOX_START, "disk.low" to CodeErrorKind.DISK_LOW,
            "workspace.missing" to CodeErrorKind.WORKSPACE_MISSING, "runner.restart" to CodeErrorKind.RUNNER_RESTART,
            "budget.calls" to CodeErrorKind.BUDGET_CALLS, "budget.wall" to CodeErrorKind.BUDGET_WALL,
            "stall" to CodeErrorKind.STALL, "loop" to CodeErrorKind.LOOP, "model.error" to CodeErrorKind.MODEL_ERROR,
            // session modes (SPEC §25.16)
            "auto.cap_wall" to CodeErrorKind.AUTO_CAP_WALL, "auto.cap_calls" to CodeErrorKind.AUTO_CAP_CALLS,
            "auto.cap_failures" to CodeErrorKind.AUTO_CAP_FAILURES,
            // ticket #42: done.status == "paused" (resumed by any message or «Riprendi»)
            "auto.paused_failures" to CodeErrorKind.AUTO_PAUSED_FAILURES,
        )
        val modes = mapOf(
            "code.auto_confirm" to CodeErrorKind.AUTO_CONFIRM, "code.mode_workspace" to CodeErrorKind.MODE_WORKSPACE,
            "code.openspec_consent" to CodeErrorKind.OPENSPEC_CONSENT, "code.mode_not_stricter" to CodeErrorKind.MODE_NOT_STRICTER,
            "code.mode_busy" to CodeErrorKind.MODE_BUSY, "code.plan_none" to CodeErrorKind.PLAN_NONE,
            "code.plan_feedback" to CodeErrorKind.PLAN_FEEDBACK, "code.plan_state" to CodeErrorKind.PLAN_STATE,
            "code.plan_busy" to CodeErrorKind.PLAN_BUSY,
            // work spaces (SPEC §55)
            "code.space_forbidden" to CodeErrorKind.SPACE_FORBIDDEN, "code.project_required" to CodeErrorKind.PROJECT_REQUIRED,
            "code.not_primary" to CodeErrorKind.NOT_PRIMARY, "code.mode_work" to CodeErrorKind.MODE_WORK,
            "code.personal_only" to CodeErrorKind.PERSONAL_ONLY, "code.manage_forbidden" to CodeErrorKind.MANAGE_FORBIDDEN,
            "code.work_only" to CodeErrorKind.WORK_ONLY,
        )
        (http + done + modes).forEach { (code, kind) -> assertEquals(kind, CodeErrors.kindOf(code), code) }
        assertEquals(CodeErrorKind.values().toSet(), (http + done + modes).values.toSet(), "no kind without a code")
    }

    @Test fun unknownCodesShowTheServerMessage() {
        assertNull(CodeErrors.kindOf("code.something_new"))
        assertNull(CodeErrors.kindOf(null))
        val s = session("""{"id":"s1","status":"error","error":{"code":"code.something_new","message":"New failure"}}""")
        val shown = assertNotNull(CodeErrors.shown(s, CodeLive(), active = false))
        assertNull(shown.kind)
        assertEquals("New failure", shown.message)
        assertFalse(shown.resumable)
    }

    @Test fun theSessionErrorIsReadAsObjectOrPlainString() {
        val obj = session("""{"id":"s1","error":{"code":"disk.low","message":"3 GB free"},"resumable":true}""")
        assertEquals("disk.low", obj.lastError?.code)
        val shown = assertNotNull(CodeErrors.shown(obj, CodeLive(), active = false))
        assertEquals(CodeErrorKind.DISK_LOW, shown.kind)
        assertTrue(shown.resumable)
        // a P2 server sent a plain string
        val str = session("""{"id":"s1","error":"runner unreachable"}""")
        assertEquals("", str.lastError?.code)
        assertEquals("runner unreachable", str.lastError?.message)
        assertNull(session("""{"id":"s1","error":null}""").lastError)
        // nothing to show while the agent works, nor after a prompt that went well
        assertNull(CodeErrors.shown(obj, CodeLive(), active = true))
        val ok = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"user_message","text":"x"}"""), ev("""{"seq":2,"type":"done","status":"ok","text":"done"}""")))
        assertNull(CodeErrors.shown(obj, ok, active = false))
    }

    @Test fun theP3SessionFieldsAreParsed() {
        val s = session("""{"id":"s1","status":"queued","queue":{"position":2,"length":3},
            "budget":{"wall_s":1200,"max_llm_calls":60,"prompt_llm_calls":0,"prompt_elapsed_s":0},
            "usage":{"llm_calls":4,"input":30000,"output":15000,"cache_read":0},
            "cost":{"amount":0.42,"currency":"USD","estimated":true},"paid":true,"resumable":false,"parked":true,
            "summary":"Added a helper and its tests.","memory":{"sessions":2,"graph":true,"lessons":1,"doc":false}}""")
        assertEquals(2, s.queue?.position); assertEquals(3, s.queue?.length)
        assertEquals(0.42, s.cost?.amount)
        assertTrue(s.paid); assertTrue(s.parked)
        assertEquals("Added a helper and its tests.", s.summary)
        assertEquals(CodeMemory(2, true, 1, false), codeContextOf(s, CodeLive()))
        // an older server: all absent, nothing breaks
        val old = session("""{"id":"s2","status":"idle"}""")
        assertNull(old.queue); assertNull(old.cost); assertFalse(old.paid); assertNull(codeContextOf(old, CodeLive()))
        assertNull(CodeBudgetView.of(old, CodeLive()))
    }
}

class CodeP3BudgetAndFormatTest {
    @Test fun theBudgetBarUsesTheLiveUsageAndTheFullerLimit() {
        val s = CodeSession("s1", budget = CodeBudget(wallS = 1200.0, maxLlmCalls = 60))
        val live = CodeReducer.apply(CodeLive(), ev("""{"seq":1,"type":"usage","llm_calls":12,"input":40000,"output":5000,"cache_read":0,
            "prompt_llm_calls":12,"prompt_elapsed_s":900,"budget":{"wall_s":1200,"max_llm_calls":60}}"""))
        val b = assertNotNull(CodeBudgetView.of(s, live))
        assertEquals(12, b.llmCalls)
        assertEquals(45_000L, b.tokens)
        assertEquals(0.75f, b.fraction) // time (900/1200) is fuller than calls (12/60)
        assertNull(CodeBudgetView.of(CodeSession("s1", budget = CodeBudget()), CodeLive()), "no limits: no bar")
    }

    @Test fun durationsTokensAndMoney() {
        assertEquals("3:10", CodeFormat.duration(190.4))
        assertEquals("20:00", CodeFormat.duration(1200.0))
        assertEquals("1:02:05", CodeFormat.duration(3725.0))
        assertEquals("850", CodeFormat.tokens(850))
        assertEquals("45k", CodeFormat.tokens(45_000))
        assertEquals("1.2M", CodeFormat.tokens(1_234_567))
        assertEquals("0,012 $", CodeFormat.money(0.012, "USD", decimalComma = true))
        assertEquals("0.0004 $", CodeFormat.money(0.0004, "USD", decimalComma = false))
        assertEquals("1,25 €", CodeFormat.money(1.25, "EUR", decimalComma = true))
        assertEquals("3 $" to "15 $", CodeFormat.pricePerMtok(ModelCost(3.0, 15.0, "USD"), decimalComma = true))
        assertEquals("0,250 €" to "1,25 €", CodeFormat.pricePerMtok(ModelCost(0.25, 1.25, "EUR"), decimalComma = true))
        assertNull(CodeFormat.pricePerMtok(ModelCost(null, 2.0), decimalComma = true))
        assertNull(CodeFormat.pricePerMtok(null, decimalComma = true))
    }
}

class CodeP3PaidModelsTest {
    private val rows = listOf(
        CodeModelInfo(id = "openrouter/vendor/big", paid = true, codeRoles = listOf("executor", "planner"),
            cost = ModelCost(3.0, 15.0), costNote = "Billed by the provider"),
        CodeModelInfo(id = "local-coder", codeRoles = listOf("executor")),
        CodeModelInfo(id = "local-planner", codeRoles = listOf("planner")),
    )

    @Test fun paidModelsComeAfterTheLocalOnesInEachRole() {
        assertEquals(listOf("local-coder", "openrouter/vendor/big"), PaidModels.forRole(rows, "executor").map { it.id })
        assertEquals(listOf("local-planner", "openrouter/vendor/big"), PaidModels.forRole(rows, "planner").map { it.id })
        assertTrue(PaidModels.isPaid(rows, "openrouter/vendor/big"))
        assertFalse(PaidModels.isPaid(rows, "local-coder"))
        assertFalse(PaidModels.isPaid(rows, null))
    }

    @Test fun theCostNoteShowsWhenAPaidModelIsSelected() {
        val f = NewSessionForm(models = rows, loading = false, executor = "local-coder")
        assertTrue(f.costNotes.isEmpty())
        assertEquals(listOf("Billed by the provider"), f.copy(planner = "openrouter/vendor/big").costNotes)
    }

    @Test fun theRegistryRowParsesThePrice() {
        val m = BrainJson.decodeFromString(CodeModelInfo.serializer(),
            """{"id":"anthropic/model-y","label":"Model Y","provider":"anthropic","kind":"api","paid":true,"available":true,
               "cost":{"input_per_mtok":3,"output_per_mtok":15,"currency":"USD"},"cost_note":"Billed by the provider","context_window":200000}""")
        assertTrue(m.paid)
        assertEquals(3.0, m.cost?.inputPerMtok)
        assertEquals(15.0, m.cost?.outputPerMtok)
    }
}
