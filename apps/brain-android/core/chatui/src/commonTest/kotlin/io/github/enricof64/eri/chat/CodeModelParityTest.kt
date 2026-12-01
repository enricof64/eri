// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeModelChoice
import io.github.enricof64.eri.chat.code.CodeModelPick
import io.github.enricof64.eri.chat.code.CodeNotice
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.NewSessionForm
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.CodeModelRef
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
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

// SPEC §125: ERI Code's model choice, aligned with ERI Chat. Fictional data only.
@OptIn(ExperimentalCoroutinesApi::class)
class CodeModelParityTest {
    private val levels = listOf("off", "low", "medium", "high")
    private val base = CodeModelInfo("local-27b", label = "Local 27B", codeRoles = listOf("executor", "planner"),
        supportsThinking = true, reasoningLevels = listOf("low", "medium", "high"), reasoningOptions = levels,
        defaultReasoning = "off", startReasoning = "high")
    private val variant = CodeModelInfo("local-27b-high", label = "Local 27B", codeRoles = listOf("executor"),
        variantOf = "local-27b", variantReasoning = "high")
    private val plain = CodeModelInfo("plain-coder", label = "Plain Coder", codeRoles = listOf("executor"))
    private val paid = CodeModelInfo("vendor/model-x", label = "Model X", paid = true, cloud = true,
        codeRoles = listOf("executor", "planner"), supportsThinking = true, reasoningOptions = listOf("off", "on"), startReasoning = "on")
    private val rows = listOf(variant, base, plain, paid)

    private fun ev(json: String): JsonObject = BrainJson.parseToJsonElement(json).jsonObject

    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    @Test fun variantsAreFoldedIntoTheirBase() {
        assertEquals(listOf("local-27b", "plain-coder", "vendor/model-x"), CodeModelChoice.forRole(rows, "executor").map { it.id })
        assertEquals(listOf("local-27b", "vendor/model-x"), CodeModelChoice.forRole(rows, "planner").map { it.id })
    }

    @Test fun aVariantIdSelectsItsBaseWithItsReasoning() {
        assertEquals(CodeModelPick("local-27b", "high"), CodeModelChoice.resolve(rows, "local-27b-high"))
        // a base row starts from the server's start option; a model without options has none
        assertEquals(CodeModelPick("local-27b", "high"), CodeModelChoice.resolve(rows, "local-27b"))
        assertEquals(CodeModelPick("plain-coder", null), CodeModelChoice.resolve(rows, "plain-coder"))
        // an id the list does not know is kept as is
        assertEquals(CodeModelPick("gone", null), CodeModelChoice.resolve(rows, "gone"))
    }

    @Test fun theReasoningSentIsAnOptionOfThatModel() {
        assertEquals("low", CodeModelChoice.reasoningFor(rows, "local-27b", "low"))
        assertEquals("high", CodeModelChoice.reasoningFor(rows, "local-27b", "xhigh"))
        assertNull(CodeModelChoice.reasoningFor(rows, "plain-coder", "high"))
    }

    @Test fun displayUsesTheLabelAndTheReasoningWords() {
        val words: (String) -> String = { if (it == "off") "No ragionamento" else "Ragiona · $it" }
        val ref = CodeModelRef("local-27b-high", "local-27b", "Local 27B", reasoning = "high")
        assertEquals("Local 27B · Ragiona · high", CodeModelChoice.display(ref, "local-27b-high", words))
        assertEquals("Local 27B · No ragionamento", CodeModelChoice.display(ref.copy(reasoning = "off"), null, words))
        assertEquals("Local 27B", CodeModelChoice.display(ref.copy(reasoning = null), null, words))
        // an older server: the raw id is all there is
        assertEquals("eri-nothink", CodeModelChoice.display(null, "eri-nothink", words))
        assertNull(CodeModelChoice.display(null, null, words))
        assertEquals(ModelLocation.API, CodeModelChoice.location(ref.copy(paid = true)))
        assertEquals(ModelLocation.SERVER, CodeModelChoice.location(ref))
    }

    @Test fun theNewSessionFormSendsTheReasoning() {
        var f = NewSessionForm(models = rows, project = "demo-app").withExecutor("local-27b-high")
        assertEquals("local-27b", f.executor)
        assertEquals("high", f.reasoning)
        assertEquals(levels, f.reasoningOptions)
        f = f.copy(reasoning = "low").withPlanner("vendor/model-x")
        assertEquals("on", f.plannerReasoning)
        val req = f.request()
        assertEquals("local-27b", req.model)
        assertEquals("low", req.reasoning)
        assertEquals("vendor/model-x", req.plannerModel)
        assertEquals("on", req.plannerReasoning)
        val none = f.withExecutor("plain-coder").withPlanner(null).request()
        assertNull(none.reasoning)
        assertNull(none.plannerModel)
        assertNull(none.plannerReasoning)
    }

    @Test fun aDefaultVariantOpensTheFormOnItsBase() = runTest {
        val f = FakeCode().apply { modelList = CodeModelList(rows, mapOf("code_executor" to "local-27b-high")) }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        val form = vm.state.value.form!!
        assertEquals("local-27b", form.executor)
        assertEquals("high", form.reasoning)
        assertFalse(form.executors.any { it.variantOf != null })
    }

    @Test fun theModelChangesOnlyBetweenPrompts() = runTest {
        val f = FakeCode().apply {
            modelList = CodeModelList(rows)
            session = session.copy(status = "running", model = "local-27b-high",
                modelInfo = CodeModelRef("local-27b-high", "local-27b", "Local 27B", "high"))
        }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        val running = vm.state.value.open!!
        assertEquals(CodeModelPick("local-27b", "high"), running.currentModel)
        assertFalse(running.canChangeModel)
        vm.changeModel("plain-coder")
        assertTrue(f.modelChanges.isEmpty(), "never while a prompt runs")
        vm.home()

        f.session = f.session.copy(status = "idle")
        vm.open("s1")
        assertTrue(vm.state.value.open!!.canChangeModel)
        vm.changeReasoning("low")
        assertEquals(null, f.modelChanges.last().model)
        assertEquals("low", f.modelChanges.last().reasoning)
        vm.changeModel("plain-coder")
        assertEquals("plain-coder", f.modelChanges.last().model)
        assertNull(f.modelChanges.last().reasoning)
        assertEquals("Label of plain-coder", vm.state.value.open!!.session.modelInfo!!.label)
        vm.home()
    }

    @Test fun aPaidModelIsConfirmedFirst() = runTest {
        val f = FakeCode().apply { modelList = CodeModelList(rows); session = session.copy(status = "idle", model = "local-27b") }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        vm.changeModel("vendor/model-x")
        assertTrue(f.modelChanges.isEmpty())
        assertEquals("vendor/model-x", vm.state.value.open!!.paidSwitch?.id)
        vm.cancelPaidSwitch()
        assertNull(vm.state.value.open!!.paidSwitch)
        assertTrue(f.modelChanges.isEmpty())
        vm.changeModel("vendor/model-x")
        vm.confirmPaidSwitch()
        assertEquals("vendor/model-x", f.modelChanges.single().model)
        assertEquals("on", f.modelChanges.single().reasoning)
        vm.home()
    }

    @Test fun aRefusedChangeShowsTheErrorAndKeepsTheModel() = runTest {
        val f = FakeCode().apply {
            modelList = CodeModelList(rows)
            session = session.copy(status = "idle", model = "local-27b", modelInfo = CodeModelRef("local-27b", "local-27b", "Local 27B", "off"))
            modelRefusal = BrainApiException(409, "session.busy", "the session is working")
        }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        val notices = mutableListOf<CodeNotice>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.changeModel("plain-coder")
        assertIs<CodeNotice.Error>(notices.single())
        val o = vm.state.value.open!!
        assertEquals("Local 27B", o.session.modelInfo!!.label)
        assertNull(o.busy)
        vm.home()
    }

    @Test fun theModelEventAndStepAreRecorded() {
        val live = CodeReducer.applyAll(io.github.enricof64.eri.chat.code.CodeLive(), listOf(
            ev("""{"seq":1,"type":"model","from":"local-27b","model":"plain-coder"}"""),
            ev("""{"seq":2,"type":"step","step":{"id":"model-1","kind":"model","name":"plain-coder","text":"Plain Coder","status":"ok"}}"""),
            ev("""{"seq":3,"type":"step","step":{"id":"model-2","kind":"model","name":"local-27b","text":"Local 27B","mode":"high","status":"ok"}}"""),
        ))
        assertEquals("plain-coder", live.model)
        val rows = StepTimeline.rows(live.turns.single().steps)
        assertEquals(listOf(TimelineRow.ModelChange("model-1", "Plain Coder"), TimelineRow.ModelChange("model-2", "Local 27B", "high")), rows)
    }

    @Test fun anOlderSessionWithoutModelInfoFallsBackToItsId() {
        val s = CodeSession(id = "s9", model = "local-27b-high")
        assertEquals(CodeModelPick("local-27b", "high"), CodeModelChoice.current(s, rows))
        assertEquals(CodeModelPick("plain-coder", null), CodeModelChoice.current(s.copy(model = "plain-coder"), rows))
    }

    @Test fun modelStepIsAKnownKind() {
        val steps = StepTimeline.apply(emptyList(), ChatStep(id = "m", kind = ChatStep.MODEL, text = "Local 27B"))
        assertEquals(1, steps.size)
    }
}
