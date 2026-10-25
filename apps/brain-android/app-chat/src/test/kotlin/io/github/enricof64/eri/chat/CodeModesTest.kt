package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeAutoView
import io.github.enricof64.eri.chat.code.CodeErrorKind
import io.github.enricof64.eri.chat.code.CodeErrors
import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeMode
import io.github.enricof64.eri.chat.code.CodeNotice
import io.github.enricof64.eri.chat.code.CodePermission
import io.github.enricof64.eri.chat.code.CodePlans
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.CodeSessionMode
import io.github.enricof64.eri.chat.code.CodeTab
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.NewSessionForm
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.CodeAuto
import io.github.enricof64.eri.shared.history.CodeAutoCaps
import io.github.enricof64.eri.shared.history.CodeAutoUsed
import io.github.enricof64.eri.shared.history.CodePlan
import io.github.enricof64.eri.shared.history.CodePlanDocs
import io.github.enricof64.eri.shared.history.CodePlanResponse
import io.github.enricof64.eri.shared.history.CodePlanTask
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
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

// Fictional data only.
private fun ev(json: String): JsonObject = BrainJson.parseToJsonElement(json).jsonObject

class CodePrTest {
    /** SPEC §97: the session's PR and «approva per questa sessione» decode from the server JSON. */
    @Test fun prAndRememberDecode() {
        val json = """{"id":"s1","status":"finished","pr":{"number":12,"url":"https://github.com/acme/app/pull/12",
            "state":"open","draft":true,"merged":false,"mergeable_state":"draft","merge_ready":true,
            "ci":{"state":"success","total":10,"passed":10,"failed":0,"pending":0},"checked_at":1.5},
            "pending_approvals":[{"request_id":"r1","reason":"network tool","tool":"bash","args":"curl x","remember":true}]}"""
        val s = BrainJson.decodeFromString(CodeSession.serializer(), json)
        val pr = s.pr!!
        assertEquals(12, pr.number)
        assertTrue(pr.mergeReady)
        assertEquals(10, pr.ci.passed)
        assertEquals("draft", pr.mergeableState)
        assertTrue(s.pendingApprovals.first().remember)
        // an older server: no PR, nothing to remember
        val old = BrainJson.decodeFromString(CodeSession.serializer(), """{"id":"s2","pending_approvals":[{"request_id":"r2"}]}""")
        assertNull(old.pr)
        assertFalse(old.pendingApprovals.first().remember)
    }
}

class CodeSessionModeTest {
    @Test fun onlyStricterTargets() {
        assertEquals(listOf("classic", "plan", "task"), CodeSessionMode.targets("auto"))
        assertEquals(listOf("plan"), CodeSessionMode.targets("classic"))
        assertEquals(listOf("plan"), CodeSessionMode.targets("task"))
        assertEquals(emptyList(), CodeSessionMode.targets("plan"))
        // an older server sends no mode: it is classic
        assertEquals(listOf("plan"), CodeSessionMode.targets(null))
        assertTrue(CodeSessionMode.strictness("auto") < CodeSessionMode.strictness("classic"))
        assertEquals(CodeSessionMode.strictness("classic"), CodeSessionMode.strictness("task"))
    }

    @Test fun planHelpers() {
        val tasks = listOf(
            CodePlanTask("1.1", "Add slugify()", true, "1. Helper"),
            CodePlanTask("1.2", "Unit tests", false, "1. Helper"),
            CodePlanTask("2.1", "Use it in the router", false, "2. Wiring"),
            CodePlanTask("3.1", "Loose task", false, null),
        )
        val groups = CodePlans.sections(tasks)
        assertEquals(listOf("1. Helper", "2. Wiring", null), groups.map { it.first })
        assertEquals(2, groups[0].second.size)
        assertEquals(0.25f, CodePlans.progress(CodePlan(state = "applying", done = 1, total = 4)))
        // without counters: counted from the tasks
        assertEquals(0.25f, CodePlans.progress(CodePlan(state = "applying", tasks = tasks)))
        assertEquals(0f, CodePlans.progress(null))
        assertTrue(CodePlans.canReview("plan", CodePlan(state = "proposed")))
        assertFalse(CodePlans.canReview("task", CodePlan(state = "proposed")))
        assertFalse(CodePlans.canReview("plan", CodePlan(state = "applying")))
        assertNull(CodePlans.review("revise", "   "))
        assertEquals("Keep the old API", CodePlans.review("revise", " Keep the old API ")!!.feedback)
        assertEquals("", CodePlans.review("approve", "ignored")!!.feedback)
        assertNull(CodePlans.review("delete", ""))
        // a summary without tasks keeps the known ones
        val merged = CodePlans.merge(CodePlan(tasks = tasks), CodePlan(state = "archived", done = 4, total = 4))
        assertEquals(4, merged.tasks!!.size)
        assertEquals("archived", merged.state)
    }

    @Test fun capErrorsAreKnown() {
        assertEquals(CodeErrorKind.AUTO_CAP_WALL, CodeErrors.kindOf("auto.cap_wall"))
        assertEquals(CodeErrorKind.AUTO_CAP_CALLS, CodeErrors.kindOf("auto.cap_calls"))
        assertEquals(CodeErrorKind.AUTO_CAP_FAILURES, CodeErrors.kindOf("auto.cap_failures"))
        assertEquals(CodeErrorKind.OPENSPEC_CONSENT, CodeErrors.kindOf("code.openspec_consent"))
        assertEquals(CodeErrorKind.MODE_NOT_STRICTER, CodeErrors.kindOf("code.mode_not_stricter"))
        assertEquals(CodeErrorKind.PLAN_FEEDBACK, CodeErrors.kindOf("code.plan_feedback"))
    }

    @Test fun capOutcomeIsShownWithItsCode() {
        val live = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"user_message","text":"Refactor the router"}"""),
            ev("""{"seq":2,"type":"done","status":"cap","error_code":"auto.cap_calls","error":"Auto mode: 200 LLM calls used up",
                "auto":{"caps":{"wall_s":3600,"llm_calls":200,"failures":5,"registries":false},
                        "used":{"wall_s":1250.5,"llm_calls":200,"failures":1,"auto_approved":14}}}"""),
        ))
        assertEquals("cap", live.turns.single().outcome)
        val shown = CodeErrors.shown(CodeSession(id = "s1", sessionMode = "auto"), live, active = false)!!
        assertEquals(CodeErrorKind.AUTO_CAP_CALLS, shown.kind)
        val v = CodeAutoView.of("auto", CodeSession(id = "s1"), live)!!
        assertEquals(CodeAutoView(200, 200, 20, 60, 1, 5, 14), v)
        assertNull(CodeAutoView.of("classic", CodeSession(id = "s1"), live))
    }

    @Test fun hostAccessDecodesAndHasDefaults() {
        val json = """{"id":"s1","host_access":{"state":"on","until":1700000000.5,"by":"phone"}}"""
        val s = BrainJson.decodeFromString(CodeSession.serializer(), json)
        assertEquals("on", s.hostAccess!!.state)
        assertEquals(1700000000.5, s.hostAccess!!.until)
        assertEquals("phone", s.hostAccess!!.by)
        assertNull(s.hostAccess!!.why)

        val noAccess = """{"id":"s1"}"""
        val s2 = BrainJson.decodeFromString(CodeSession.serializer(), noAccess)
        assertNull(s2.hostAccess)

        val withDefaults = """{"id":"s1","host_access":{"state":"off"}}"""
        val s3 = BrainJson.decodeFromString(CodeSession.serializer(), withDefaults)
        assertEquals("off", s3.hostAccess!!.state)
        assertNull(s3.hostAccess!!.until)
        assertNull(s3.hostAccess!!.by)
    }
}

class CodeModesReducerTest {
    @Test fun planModeAndCheckpointEvents() {
        val s = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"user_message","text":"Add a slugify helper"}"""),
            ev("""{"seq":2,"type":"plan","plan":{"state":"proposed","change":"add-slugify","revision":1,"current":null,"error":null,
                "verify":null,"validation":{"ok":true,"output":""},"archived_as":null,"light":false,"init":true,"done":0,"total":2,
                "tasks":[{"id":"1.1","text":"Add slugify()","done":false,"section":"1. Helper"},
                         {"id":"1.2","text":"Unit tests","done":false,"section":"1. Helper"}]}}"""),
            ev("""{"seq":3,"type":"mode","from":"classic","to":"plan"}"""),
            ev("""{"seq":4,"type":"step","step":{"id":"task-1.1","kind":"task","name":"1.1","text":"Add slugify()","status":"running"}}"""),
            ev("""{"seq":5,"type":"step","step":{"id":"task-1.1","kind":"task","name":"1.1","text":"Add slugify()","status":"ok","ms":42000}}"""),
            ev("""{"seq":6,"type":"step","step":{"id":"auto-ab12cd34","kind":"auto_approved","name":"bash","args":"npm test","text":"runs a command","status":"ok"}}"""),
            ev("""{"seq":7,"type":"approval_resolved","request_id":"ab12cd34ef","approved":true,"auto":true}"""),
            ev("""{"seq":8,"type":"checkpoint","task":"1.1","commit":"abc1234def"}"""),
            ev("""{"seq":9,"type":"plan","plan":{"state":"applying","change":"add-slugify","revision":1,"current":"1.2","done":1,"total":2,
                "tasks":[{"id":"1.1","text":"Add slugify()","done":true,"section":"1. Helper"},
                         {"id":"1.2","text":"Unit tests","done":false,"section":"1. Helper"}]}}"""),
        ))
        assertEquals("plan", s.sessionMode)
        assertEquals("applying", s.plan!!.state)
        assertEquals("1.2", s.plan!!.current)
        assertTrue(s.plan!!.tasks!![0].done)
        assertEquals(listOf("task", "auto_approved"), s.turns.single().steps.map { it.kind })
        assertEquals("ok", s.turns.single().steps[0].status)
        assertEquals("abc1234def", s.checkpoints.single().commit)
        assertTrue(s.resolved["ab12cd34ef"] == true)

        // done carries a plan summary without tasks: the tasks stay
        val end = CodeReducer.apply(s, ev("""{"seq":10,"type":"done","status":"ok","plan":{"state":"archived","done":2,"total":2,
            "archived_as":"2026-10-09-add-slugify"}}"""))
        assertEquals("archived", end.plan!!.state)
        assertEquals("2026-10-09-add-slugify", end.plan!!.archivedAs)
        assertEquals(2, end.plan!!.tasks!!.size)
    }

    @Test fun planErrorDecodes() {
        val s = CodeReducer.apply(CodeLive(), ev("""{"seq":1,"type":"plan","plan":{"state":"failed","change":"add-slugify","done":2,"total":2,
            "error":{"code":"plan.verify_failed","message":"check: 1 failed","failed":["check"]},
            "verify":{"check":{"ok":false,"rc":1,"output":"1 failed"},"validate":{"ok":true,"output":""},"review":{"ok":null,"text":"?"}}}}"""))
        val p = s.plan!!
        assertEquals("check: 1 failed", p.error!!.message)
        assertEquals(listOf("check"), p.error!!.failed)
        assertEquals(false, p.verify!!.check!!.ok)
        assertNull(p.verify!!.review!!.ok)
    }

    @Test fun timelineRowsForTaskAndAutoApproved() {
        val rows = StepTimeline.rows(listOf(
            ChatStep(id = "task-1.1", kind = ChatStep.TASK, name = "1.1", text = "Add slugify()", status = "error", error = "tests fail"),
            ChatStep(id = "auto-1", kind = ChatStep.AUTO_APPROVED, name = "bash", args = "npm test", text = "runs a command", status = "ok"),
        ))
        val t = assertIs<TimelineRow.Task>(rows[0])
        assertEquals("1.1", t.id)
        assertEquals("error", t.status)
        assertEquals("tests fail", t.error)
        val a = assertIs<TimelineRow.AutoApproved>(rows[1])
        assertEquals("bash", a.tool)
        assertEquals("npm test", a.args)
        assertEquals("runs a command", a.reason)
        // unknown kinds are still dropped
        assertEquals(emptyList(), StepTimeline.apply(emptyList(), ChatStep(id = "x", kind = "mystery")))
    }
}

class NewSessionFormModesTest {
    private val projects = listOf(
        CodeProject("demo-app", git = true, kind = "repo", branch = "main", openspec = true, openspecSpecs = 3),
        CodeProject("demo-lib", git = true, kind = "repo", branch = "main", openspec = false),
    )
    private val base = NewSessionForm(projects = projects, loading = false, project = "demo-app", task = "Add a slugify helper",
        executor = "local-coder")

    @Test fun classicIsTheDefaultAndSentExplicitly() {
        assertEquals(CodeSessionMode.CLASSIC, base.sessionMode)
        val r = base.request()
        assertEquals("classic", r.sessionMode)
        assertNull(r.openspecInit)
        assertNull(r.autoConfirmed)
    }

    @Test fun planNeedsConsentOnlyWithoutOpenspec() {
        val onSpec = base.copy(sessionMode = CodeSessionMode.PLAN)
        assertFalse(onSpec.needsOpenspecConsent)
        assertEquals(3, onSpec.projectOpenspecSpecs)
        assertTrue(onSpec.canCreate)
        val noSpec = onSpec.copy(project = "demo-lib")
        assertTrue(noSpec.needsOpenspecConsent)
        assertFalse(noSpec.canCreate)
        val ok = noSpec.copy(openspecConsent = true)
        assertTrue(ok.canCreate)
        assertEquals(true, ok.request().openspecInit)
        // a new project always asks
        val fresh = base.copy(mode = CodeMode.NEW, slug = "demo-new", sessionMode = CodeSessionMode.TASK)
        assertTrue(fresh.needsOpenspecConsent)
        assertNull(fresh.projectOpenspecSpecs)
    }

    @Test fun planAndTaskAreNotAllowedDirectly() {
        val f = base.copy(mode = CodeMode.DIRECT)
        assertFalse(f.sessionModeAllowed(CodeSessionMode.PLAN))
        assertFalse(f.sessionModeAllowed(CodeSessionMode.TASK))
        assertTrue(f.sessionModeAllowed(CodeSessionMode.AUTO))
        // switching to direct with Plan chosen falls back to Classic
        assertEquals(CodeSessionMode.CLASSIC, base.copy(sessionMode = CodeSessionMode.PLAN, mode = CodeMode.DIRECT).normalized().sessionMode)
    }

    @Test fun autoConfirmedOnlyAfterTheConfirmStep() {
        val f = base.copy(sessionMode = CodeSessionMode.AUTO)
        assertNull(f.request().autoConfirmed)
        assertEquals(true, f.request(autoConfirmed = true).autoConfirmed)
        // the flag never leaks into another mode
        assertNull(base.request(autoConfirmed = true).autoConfirmed)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class CodeModesViewModelTest {
    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    @Test fun autoAsksAConfirmBeforeCreating() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        vm.editForm { it.copy(sessionMode = CodeSessionMode.AUTO, task = "Refactor the router") }
        vm.create()
        assertTrue(f.created.isEmpty())
        assertTrue(vm.state.value.form!!.confirmAuto)
        vm.cancelAuto()
        assertFalse(vm.state.value.form!!.confirmAuto)
        assertTrue(f.created.isEmpty())
        vm.create()
        vm.confirmAuto()
        val sent = f.created.single()
        assertEquals("auto", sent.sessionMode)
        assertEquals(true, sent.autoConfirmed)
        vm.home()
    }

    @Test fun directWorkspaceDropsPlanMode() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        vm.editForm { it.copy(sessionMode = CodeSessionMode.PLAN) }
        // "notes" is a plain folder: direct mode, so Plan is not possible
        vm.pickProject("notes")
        assertEquals(CodeMode.DIRECT, vm.state.value.form!!.mode)
        assertEquals(CodeSessionMode.CLASSIC, vm.state.value.form!!.sessionMode)
        vm.home()
    }

    @Test fun planTabReviewAndLivePlan() = runTest {
        val f = FakeCode()
        val proposed = CodePlan(state = "proposed", change = "add-slugify", revision = 1, total = 2,
            tasks = listOf(CodePlanTask("1.1", "Add slugify()"), CodePlanTask("1.2", "Unit tests")))
        f.session = f.session.copy(status = "idle", sessionMode = "plan", plan = proposed)
        f.planResponse = CodePlanResponse(proposed, "plan", CodePlanDocs(change = "add-slugify", proposal = "## Why\nSlugs.", tasks = "- [ ] 1.1 Add slugify()"))
        f.reviewAnswer = ev("""{"plan":{"state":"approved","change":"add-slugify","revision":1,"total":2,"done":0},"started":true}""")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        var o = vm.state.value.open!!
        assertTrue(o.hasPlan)
        assertEquals(listOf(CodeTab.ACTIVITY, CodeTab.PLAN, CodeTab.CHANGES), o.tabs)
        assertEquals("## Why\nSlugs.", o.planDocs!!.docs!!.proposal)
        assertTrue(o.canReview)
        assertEquals(listOf<String>(), o.modeTargets)

        // revise without feedback: nothing is sent
        vm.reviewPlan("revise", "  ")
        assertTrue(f.reviews.isEmpty())
        vm.reviewPlan("approve")
        assertEquals("approve" to "", f.reviews.single())
        o = vm.state.value.open!!
        assertEquals("approved", o.plan!!.state)
        // the tasks known before survive the summary in the answer
        assertEquals(2, o.plan!!.tasks!!.size)
        assertFalse(o.canReview)
        assertTrue(CodeNotice.PlanApproved in notices)

        // the stream moves the plan on
        f.live.send(ev("""{"seq":1,"type":"plan","plan":{"state":"applying","change":"add-slugify","current":"1.1","done":0,"total":2,
            "tasks":[{"id":"1.1","text":"Add slugify()","done":false},{"id":"1.2","text":"Unit tests","done":false}]}}"""))
        runCurrent()
        assertEquals("1.1", vm.state.value.open!!.plan!!.current)
        vm.home()
    }

    @Test fun reviseSendsTheFeedback() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(status = "idle", sessionMode = "plan", plan = CodePlan(state = "proposed", change = "add-slugify"))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        vm.reviewPlan("revise", " Keep the old helper too ")
        assertEquals("revise" to "Keep the old helper too", f.reviews.single())
        vm.home()
    }

    @Test fun noPlanYetIsNotAnError() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(status = "idle", sessionMode = "task")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        val d = vm.state.value.open!!.planDocs!!
        assertFalse(d.loading)
        assertNull(d.error)
        assertNull(d.docs)
        vm.home()
    }

    @Test fun changeModeAsksConsentAndRetries() = runTest {
        val f = FakeCode().apply { modeNeedsConsent = true }
        f.session = f.session.copy(status = "idle", sessionMode = "auto", auto = CodeAuto(CodeAutoCaps(3600.0, 200, 5), CodeAutoUsed(60.0, 12, 0, 3)))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        var o: OpenSession = vm.state.value.open!!
        assertEquals(listOf("classic", "plan", "task"), o.modeTargets)
        assertEquals(CodeAutoView(12, 200, 1, 60, 0, 5, 3), o.autoView)
        // not stricter: refused before calling the server
        vm.changeMode("auto")
        assertTrue(f.modeCalls.isEmpty())
        vm.changeMode("plan")
        o = vm.state.value.open!!
        assertEquals("plan", o.modeConsent)
        assertEquals("auto", o.sessionMode)
        vm.confirmModeConsent()
        assertEquals(listOf("plan" to null, "plan" to true), f.modeCalls)
        o = vm.state.value.open!!
        assertNull(o.modeConsent)
        assertEquals("plan", o.sessionMode)
        assertTrue(o.hasPlan)
        assertNull(o.autoView)
        vm.home()
    }

    @Test fun modeEventUpdatesTheBadge() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(sessionMode = "classic")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        assertFalse(vm.state.value.open!!.hasPlan)
        f.live.send(ev("""{"seq":1,"type":"mode","from":"classic","to":"plan"}"""))
        runCurrent()
        val o = vm.state.value.open!!
        assertEquals("plan", o.sessionMode)
        assertTrue(o.hasPlan)
        vm.home()
    }

    // ── permission modes (SPEC §25.17) ────────────────────────────────────

    @Test fun permissionHelpers() {
        val s = CodeSession(id = "s1")
        assertEquals("ask", CodePermission.of(s, CodeLive(), "classic"))
        assertEquals("auto", CodePermission.of(s, CodeLive(), "auto"))                 // the older spelling
        assertEquals("plan", CodePermission.of(s.copy(permissionMode = "plan"), CodeLive(), "classic"))
        val live = CodeReducer.apply(CodeLive(), ev("""{"seq":3,"type":"permission_mode","from":"ask","to":"auto"}"""))
        assertEquals("auto", CodePermission.of(s.copy(permissionMode = "ask"), live, "classic"))
        assertEquals(CodeLive(seq = 4), CodeReducer.apply(CodeLive(), ev("""{"seq":4,"type":"permission_mode","to":"yolo"}""")))
        assertEquals(listOf("ask", "auto", "plan"), CodePermission.options(s))
        assertEquals(listOf("ask", "auto", "plan", "bypass"), CodePermission.options(s.copy(permissionModes = listOf("ask", "auto", "plan", "bypass", "x"))))
        assertTrue(CodePermission.needsConfirm("ask", "auto"))
        assertTrue(CodePermission.needsConfirm("auto", "bypass"))
        assertFalse(CodePermission.needsConfirm("bypass", "auto"))
        assertFalse(CodePermission.needsConfirm("plan", "ask"))
        assertEquals("auto", CodePermission.next("ask", listOf("ask", "auto", "plan", "bypass")))
        assertEquals("ask", CodePermission.next("plan", listOf("ask", "auto", "plan")))
        assertEquals("ask", CodePermission.next("bypass", listOf("ask", "auto", "plan", "bypass")))
    }

    @Test fun readOnlyAndModeStepsHaveTheirRows() {
        val steps = listOf(
            ChatStep(id = "auto-1", kind = "auto_approved", name = "host_exec", args = "ls /etc", text = "read-only", readonly = true, status = "ok"),
            ChatStep(id = "perm-1", kind = "permission_mode", mode = "plan", text = "Plan", status = "ok"),
        ).fold(emptyList<ChatStep>()) { acc, st -> StepTimeline.apply(acc, st) }
        val rows = StepTimeline.rows(steps)
        assertEquals(TimelineRow.AutoApproved("auto-1", "host_exec", "ls /etc", "read-only", readonly = true), rows[0])
        assertEquals(TimelineRow.PermissionMode("perm-1", "plan"), rows[1])
    }

    @Test fun changePermissionConfirmsLooserModes() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(status = "running", hostTools = true)
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        assertEquals("ask", vm.state.value.open!!.permissionMode)
        vm.changePermission("plan")                                       // stricter: at once, mid-run
        assertEquals(listOf("plan" to false), f.permCalls)
        assertEquals("plan", vm.state.value.open!!.permissionMode)
        vm.changePermission("auto")                                       // looser Auto: the dialog first
        assertEquals("auto", vm.state.value.open!!.permConfirm)
        assertEquals(1, f.permCalls.size)
        vm.cancelPermission()
        assertNull(vm.state.value.open!!.permConfirm)
        vm.changePermission("auto")
        vm.confirmPermission()
        assertEquals("auto" to true, f.permCalls.last())
        val o = vm.state.value.open!!
        assertEquals("auto", o.permissionMode)
        assertNull(o.permConfirm)
        vm.changePermission("bypass")                                     // not offered: nothing happens
        assertEquals(2, f.permCalls.size)
        vm.home()
    }
}
