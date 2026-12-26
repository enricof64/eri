// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeApprovalUi
import io.github.enricof64.eri.chat.code.CodeApprovals
import io.github.enricof64.eri.chat.code.CodeAutoView
import io.github.enricof64.eri.chat.code.CodeErrorKind
import io.github.enricof64.eri.chat.code.CodeErrors
import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeMode
import io.github.enricof64.eri.chat.code.CodeNotice
import io.github.enricof64.eri.chat.code.CodePlans
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.CodeSessionSource
import io.github.enricof64.eri.chat.code.CodeTab
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.SemiAutoPolicy
import io.github.enricof64.eri.chat.code.NewSessionForm
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.CodeAuto
import io.github.enricof64.eri.shared.history.CodeAutoCaps
import io.github.enricof64.eri.shared.history.CodeAutoUsed
import io.github.enricof64.eri.shared.history.CodeModeResult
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
        assertTrue(CodePlans.canReview(CodeMode.PLAN, CodePlan(state = "proposed")))
        assertFalse(CodePlans.canReview(CodeMode.CLASSIC, CodePlan(state = "proposed")))
        assertFalse(CodePlans.canReview(CodeMode.PLAN, CodePlan(state = "applying")))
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
        assertEquals(CodeErrorKind.AUTO_PAUSED_FAILURES, CodeErrors.kindOf("auto.paused_failures"))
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
        val v = CodeAutoView.of(CodeMode.SEMI_AUTO, CodeSession(id = "s1"), live)!!
        assertEquals(CodeAutoView(200, 200, 20, 60, 1, 5, 14), v)
        assertNull(CodeAutoView.of(CodeMode.CLASSIC, CodeSession(id = "s1"), live))
    }

    /** Ticket #42: `done.status == "paused"` is resumed by any message or «Riprendi», in every mode. */
    @Test fun pausedOutcomeIsAKnownResumableError() {
        val live = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"user_message","text":"Fai 10 cose rischiose"}"""),
            ev("""{"seq":2,"type":"done","status":"paused","error_code":"auto.paused_failures",
                "error":"Paused: 6 failed tool calls in a row"}"""),
        ))
        assertEquals("paused", live.turns.single().outcome)
        val shown = CodeErrors.shown(CodeSession(id = "s1", status = "idle"), live, active = false)!!
        assertEquals(CodeErrorKind.AUTO_PAUSED_FAILURES, shown.kind)
        assertTrue(shown.resumable)
        // the running session itself is not shown as a failure
        assertNull(CodeErrors.shown(CodeSession(id = "s1"), live, active = true))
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

/**
 * Semi-auto, policy review 2026-12: the app shows what the mode asks and never asks. The ids are the runner's risk categories
 * (`asklist.ASK["semi_auto"]`); the runner's test `test_the_ask_list_of_semi_auto` holds the same set.
 */
class SemiAutoPolicyTest {
    @Test fun theAskListIsTheRunnersAndNeverOverlapsTheFreeOnes() {
        assertEquals(16, SemiAutoPolicy.ASKS.size)
        assertTrue(SemiAutoPolicy.ASKS.containsAll(listOf("push_default", "force_push", "merge_default", "host_destructive", "host_service",
            "host_net_write", "host_file_write", "host_protected_read", "host_protected_write", "exfil_unknown", "mcp_write")))
        assertTrue(SemiAutoPolicy.ASKS.intersect(SemiAutoPolicy.NEVER).isEmpty())
    }

    @Test fun readsAndTheSessionsOwnWorkNeverAsk() {
        // a read is not a category at all; the free ones are the session's own work and the reads on the owner's network
        assertTrue(SemiAutoPolicy.NEVER.containsAll(listOf("local", "host_own", "host_own_rewrite", "net_read", "forge_read")))
        assertFalse("host_protected_read" in SemiAutoPolicy.NEVER)       // the one exception: files of secrets, discussed in the PR
    }

    @Test fun semiAutoIsAnAutoModeAndOnlyItsOwnPickerShowsTheLists() {
        assertTrue(CodeMode.SEMI_AUTO in CodeMode.AUTO)
        assertEquals(listOf("classic", "plan", "semi_auto", "full_auto"), CodeMode.ALL)
    }
}

/** Ticket #42: the unified code_mode of the 4 modes — mapping, wire decoding, confirmations. */
class CodeModeUnifiedTest {
    @Test fun pickerOffersExactlyTheFourModes() {
        assertEquals(listOf("classic", "plan", "semi_auto", "full_auto"), CodeMode.ALL)
    }

    @Test fun explicitLiveCodeModeWinsOverEverythingElse() {
        assertEquals("full_auto", CodeMode.of("full_auto", "classic", "classic", "ask"))
    }

    @Test fun explicitSessionCodeModeWinsOverLegacyFields() {
        assertEquals("plan", CodeMode.of(null, "plan", "classic", "ask"))
    }

    @Test fun legacyPermissionAskMapsToClassic() {
        assertEquals("classic", CodeMode.of(null, null, "classic", "ask"))
        assertEquals("classic", CodeMode.of(null, null, null, null))
    }

    @Test fun legacyPermissionAutoMapsToSemiAuto() {
        assertEquals("semi_auto", CodeMode.of(null, null, "classic", "auto"))
    }

    @Test fun legacySessionAutoMapsToSemiAuto() {
        assertEquals("semi_auto", CodeMode.of(null, null, "auto", "ask"))
    }

    /** Session plan/task wins into Plan EVEN when the (older) permission field says auto. */
    @Test fun legacySessionPlanOrTaskMapsToPlanEvenWithPermissionAuto() {
        assertEquals("plan", CodeMode.of(null, null, "plan", "auto"))
        assertEquals("plan", CodeMode.of(null, null, "task", "auto"))
    }

    @Test fun legacyPermissionPlanMapsToPlan() {
        assertEquals("plan", CodeMode.of(null, null, "classic", "plan"))
    }

    @Test fun legacyBypassMapsToFullAuto() {
        assertEquals("full_auto", CodeMode.of(null, null, "classic", "bypass"))
    }

    @Test fun needsConfirmOnlyIntoLooserModes() {
        assertTrue(CodeMode.needsConfirm("classic", "semi_auto"))
        assertTrue(CodeMode.needsConfirm("classic", "full_auto"))
        assertTrue(CodeMode.needsConfirm("plan", "full_auto"))
        assertFalse(CodeMode.needsConfirm("semi_auto", "classic"))
        assertFalse(CodeMode.needsConfirm("classic", "plan"))
        assertFalse(CodeMode.needsConfirm("full_auto", "semi_auto"))
    }

    @Test fun sessionDecodesUnifiedFields() {
        val json = """{"id":"s1","code_mode":"semi_auto","code_modes":["classic","plan","semi_auto","full_auto"],"plan_tasks":true}"""
        val s = BrainJson.decodeFromString(CodeSession.serializer(), json)
        assertEquals("semi_auto", s.codeMode)
        assertEquals(listOf("classic", "plan", "semi_auto", "full_auto"), s.codeModes)
        assertTrue(s.planTasks)
    }

    @Test fun sessionDecodesFullAutoApproval() {
        val pending = BrainJson.decodeFromString(CodeSession.serializer(),
            """{"id":"s1","full_auto":{"status":"approval_pending","approval_id":"ap1"}}""")
        assertEquals("approval_pending", pending.fullAuto?.status)
        assertEquals("ap1", pending.fullAuto?.approvalId)
        val unavailable = BrainJson.decodeFromString(CodeSession.serializer(),
            """{"id":"s1","full_auto":{"status":"unavailable","reason":"operator gate off"}}""")
        assertEquals("unavailable", unavailable.fullAuto?.status)
        assertEquals("operator gate off", unavailable.fullAuto?.reason)
        // an older server: no full_auto field at all
        val old = BrainJson.decodeFromString(CodeSession.serializer(), """{"id":"s1"}""")
        assertNull(old.fullAuto)
    }

    /** `POST .../mode` answers either the plain switch shape, or the Full-auto approval shape. */
    @Test fun modeResultDecodesBothResponseShapes() {
        val switched = BrainJson.decodeFromString(CodeModeResult.serializer(),
            """{"code_mode":"plan","from":"classic","changed":true,"session_mode":"plan",
                "code_modes":["classic","plan","semi_auto","full_auto"]}""")
        assertEquals("plan", switched.codeMode)
        assertEquals("classic", switched.from)
        assertTrue(switched.changed)
        assertEquals(listOf("classic", "plan", "semi_auto", "full_auto"), switched.codeModes)
        assertNull(switched.status)

        val pending = BrainJson.decodeFromString(CodeModeResult.serializer(),
            """{"status":"approval_pending","approval_id":"ap1"}""")
        assertEquals("approval_pending", pending.status)
        assertEquals("ap1", pending.approvalId)
        assertNull(pending.codeMode)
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

    /** Ticket #42 (SPEC update 26/10): `done.risky` — automatic safety, every mode. */
    @Test fun doneDecodesTheRiskyActionsOfTheRun() {
        val s = CodeReducer.applyAll(CodeLive(), listOf(
            ev("""{"seq":1,"type":"user_message","text":"Riavvia caddy e aggiorna il ramo principale"}"""),
            ev("""{"seq":2,"type":"done","status":"ok","risky":[
                {"at":"2026-10-26T10:00:00Z","category":"host_exec","tool":"bash","what":"restart caddy","how":"auto",
                 "safety":{"ref":"refs/eri-snapshots/caddy-a1b2","sha":"a1b2c3d"}},
                {"category":"push_default","tool":"git","what":"push to main","how":"approved",
                 "safety":{"backup_tag":"backup/before-push-def456"}}
            ]}"""),
        ))
        val t = s.turns.single()
        assertEquals("ok", t.outcome)
        assertEquals(2, t.risky.size)
        assertEquals("host_exec", t.risky[0].category)
        assertEquals("restart caddy", t.risky[0].what)
        assertEquals("refs/eri-snapshots/caddy-a1b2", t.risky[0].safety?.ref)
        assertEquals("approved", t.risky[1].how)
        assertEquals("backup/before-push-def456", t.risky[1].safety?.backupTag)
    }

    @Test fun doneWithoutRiskyKeepsItEmpty() {
        val s = CodeReducer.apply(CodeLive(), ev("""{"seq":1,"type":"done","status":"ok"}"""))
        assertEquals(emptyList<io.github.enricof64.eri.shared.history.CodeRiskyItem>(), s.turns.single().risky)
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

    /** The timeline step's `mode` now carries the unified code mode value (ticket #42). */
    @Test fun readOnlyAndModeStepsHaveTheirRows() {
        val steps = listOf(
            ChatStep(id = "auto-1", kind = "auto_approved", name = "host_exec", args = "ls /etc", text = "read-only", readonly = true, status = "ok"),
            ChatStep(id = "perm-1", kind = "permission_mode", mode = "plan", text = "Plan", status = "ok"),
        ).fold(emptyList<ChatStep>()) { acc, st -> StepTimeline.apply(acc, st) }
        val rows = StepTimeline.rows(steps)
        assertEquals(TimelineRow.AutoApproved("auto-1", "host_exec", "ls /etc", "read-only", readonly = true), rows[0])
        assertEquals(TimelineRow.PermissionMode("perm-1", "plan"), rows[1])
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
        assertEquals(CodeMode.CLASSIC, base.codeMode)
        val r = base.request()
        assertEquals("classic", r.codeMode)
        assertNull(r.planTasks)
        assertNull(r.openspecInit)
        assertNull(r.autoConfirmed)
    }

    @Test fun planNeedsConsentOnlyWithoutOpenspec() {
        val onSpec = base.copy(codeMode = CodeMode.PLAN)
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
        val fresh = base.copy(mode = CodeSessionSource.NEW, slug = "demo-new", codeMode = CodeMode.PLAN)
        assertTrue(fresh.needsOpenspecConsent)
        assertNull(fresh.projectOpenspecSpecs)
    }

    /** `plan_tasks` is only meaningful (and only ever sent) for Plan mode. */
    @Test fun planTasksOnlyForPlanMode() {
        val plan = base.copy(codeMode = CodeMode.PLAN, planTasks = true, openspecConsent = false)
        assertEquals(true, plan.request().planTasks)
        val semi = base.copy(codeMode = CodeMode.SEMI_AUTO, planTasks = true)
        assertNull(semi.request().planTasks)
        val full = base.copy(codeMode = CodeMode.FULL_AUTO, planTasks = true)
        assertNull(full.request().planTasks)
    }

    @Test fun planIsNotAllowedDirectlyButSemiAndFullAutoAre() {
        val f = base.copy(mode = CodeSessionSource.DIRECT)
        assertFalse(f.codeModeAllowed(CodeMode.PLAN))
        assertTrue(f.codeModeAllowed(CodeMode.CLASSIC))
        assertTrue(f.codeModeAllowed(CodeMode.SEMI_AUTO))
        assertTrue(f.codeModeAllowed(CodeMode.FULL_AUTO))
        // switching to direct with Plan chosen falls back to Classic
        assertEquals(CodeMode.CLASSIC, base.copy(codeMode = CodeMode.PLAN, mode = CodeSessionSource.DIRECT).normalized().codeMode)
    }

    /** `auto_confirmed` is sent for Semi-auto AND Full-auto, only after the confirm step, never for other modes. */
    @Test fun autoConfirmedOnlyAfterTheConfirmStepForSemiAndFullAuto() {
        val semi = base.copy(codeMode = CodeMode.SEMI_AUTO)
        assertNull(semi.request().autoConfirmed)
        assertEquals(true, semi.request(autoConfirmed = true).autoConfirmed)
        val full = base.copy(codeMode = CodeMode.FULL_AUTO)
        assertNull(full.request().autoConfirmed)
        assertEquals(true, full.request(autoConfirmed = true).autoConfirmed)
        // the flag never leaks into Classic or Plan
        assertNull(base.request(autoConfirmed = true).autoConfirmed)
        assertNull(base.copy(codeMode = CodeMode.PLAN).request(autoConfirmed = true).autoConfirmed)
    }

    /** The create request is the unified code_mode shape only: never the old session_mode/permission_mode fields. */
    @Test fun createRequestNeverCarriesLegacyModeFields() {
        CodeMode.ALL.forEach { m ->
            val f = base.copy(codeMode = m, openspecConsent = true)
            assertEquals(m, f.request().codeMode)
            assertNull(f.request().sessionMode)
        }
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class CodeModesViewModelTest {
    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    @Test fun semiAutoAsksAConfirmBeforeCreating() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        vm.editForm { it.copy(codeMode = io.github.enricof64.eri.chat.code.CodeMode.SEMI_AUTO, task = "Refactor the router") }
        vm.create()
        assertTrue(f.created.isEmpty())
        assertTrue(vm.state.value.form!!.confirmAuto)
        vm.cancelAuto()
        assertFalse(vm.state.value.form!!.confirmAuto)
        assertTrue(f.created.isEmpty())
        vm.create()
        vm.confirmAuto()
        val sent = f.created.single()
        assertEquals("semi_auto", sent.codeMode)
        assertEquals(true, sent.autoConfirmed)
        vm.home()
    }

    @Test fun fullAutoCreateNoticesApprovalPending() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(fullAuto = io.github.enricof64.eri.shared.history.CodeFullAutoApproval(status = "approval_pending", approvalId = "ap1"))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.newSession()
        vm.editForm { it.copy(codeMode = CodeMode.FULL_AUTO, task = "Deploy it all") }
        vm.create()
        vm.confirmAuto()
        assertEquals("full_auto", f.created.single().codeMode)
        assertTrue(CodeNotice.FullAutoApprovalPending in notices)
        job.cancel()
        vm.home()
    }

    @Test fun directWorkspaceDropsPlanMode() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.newSession()
        vm.editForm { it.copy(codeMode = CodeMode.PLAN) }
        // "notes" is a plain folder: direct mode, so Plan is not possible
        vm.pickProject("notes")
        assertEquals(CodeSessionSource.DIRECT, vm.state.value.form!!.mode)
        assertEquals(CodeMode.CLASSIC, vm.state.value.form!!.codeMode)
        vm.home()
    }

    @Test fun planTabReviewAndLivePlan() = runTest {
        val f = FakeCode()
        val proposed = CodePlan(state = "proposed", change = "add-slugify", revision = 1, total = 2,
            tasks = listOf(CodePlanTask("1.1", "Add slugify()"), CodePlanTask("1.2", "Unit tests")))
        f.session = f.session.copy(status = "idle", codeMode = "plan", codeModes = listOf("classic", "plan", "semi_auto", "full_auto"), plan = proposed)
        f.planResponse = CodePlanResponse(proposed, "plan", CodePlanDocs(change = "add-slugify", proposal = "## Why\nSlugs.", tasks = "- [ ] 1.1 Add slugify()"))
        f.reviewAnswer = ev("""{"plan":{"state":"approved","change":"add-slugify","revision":1,"total":2,"done":0},"started":true}""")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        var o = vm.state.value.open!!
        assertTrue(o.hasPlan)
        assertEquals(listOf(CodeTab.ACTIVITY, CodeTab.PLAN, CodeTab.CHANGES, CodeTab.FILES), o.tabs)
        assertEquals("## Why\nSlugs.", o.planDocs!!.docs!!.proposal)
        assertTrue(o.canReview)
        assertEquals(listOf("classic", "plan", "semi_auto", "full_auto"), o.codeModes)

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
        f.session = f.session.copy(status = "idle", codeMode = "plan", plan = CodePlan(state = "proposed", change = "add-slugify"))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        vm.reviewPlan("revise", " Keep the old helper too ")
        assertEquals("revise" to "Keep the old helper too", f.reviews.single())
        vm.home()
    }

    @Test fun noPlanYetIsNotAnError() = runTest {
        val f = FakeCode()
        // Plan mode, nothing sent yet: the «Piano» tab is shown but empty, not an error
        f.session = f.session.copy(status = "idle", codeMode = "plan")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        val d = vm.state.value.open!!.planDocs!!
        assertFalse(d.loading)
        assertNull(d.error)
        assertNull(d.docs)
        vm.home()
    }

    /** classic → plan on a project without OpenSpec: 422, ask, then retry with `openspec_init`. */
    @Test fun changeModeAsksConsentAndRetries() = runTest {
        val f = FakeCode().apply { modeNeedsConsent = true }
        f.session = f.session.copy(status = "idle", codeMode = "semi_auto",
            codeModes = listOf("classic", "plan", "semi_auto", "full_auto"),
            auto = CodeAuto(CodeAutoCaps(3600.0, 200, 5), CodeAutoUsed(60.0, 12, 0, 3)))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        var o: OpenSession = vm.state.value.open!!
        assertEquals(CodeAutoView(12, 200, 1, 60, 0, 5, 3), o.autoView)
        // already in this mode: refused before calling the server
        vm.changeMode("semi_auto")
        assertTrue(f.modeCalls.isEmpty())
        vm.changeMode("plan")
        o = vm.state.value.open!!
        assertEquals("plan", o.modeConsent)
        vm.confirmModeConsent()
        assertEquals(listOf("plan" to null, "plan" to true), f.modeCalls)
        o = vm.state.value.open!!
        assertNull(o.modeConsent)
        assertEquals("plan", o.codeMode)
        assertTrue(o.hasPlan)
        assertNull(o.autoView)
        vm.home()
    }

    /** Semi-auto/Full-auto need the chip's confirm step: [CodeViewModel.changeMode] carries it through as `confirmed`. */
    @Test fun changeModeToFullAutoWaitsForPhoneApproval() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(status = "idle", codeMode = "classic",
            codeModes = listOf("classic", "plan", "semi_auto", "full_auto"))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        vm.changeMode("full_auto", confirmed = true)
        assertEquals(listOf<Pair<String, Boolean?>>("full_auto" to null), f.modeCalls)
        // the session itself did NOT switch yet: it stays on classic until the phone approves
        assertEquals("classic", vm.state.value.open!!.codeMode)
        assertTrue(CodeNotice.FullAutoApprovalPending in notices)
        job.cancel()
        vm.home()
    }

    @Test fun changeModeToFullAutoRefusedShowsTheReason() = runTest {
        val f = FakeCode().apply { modeFullAutoRefused = true }
        f.session = f.session.copy(status = "idle", codeMode = "classic",
            codeModes = listOf("classic", "plan", "semi_auto", "full_auto"))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        vm.changeMode("full_auto", confirmed = true)
        assertTrue(notices.any { it is CodeNotice.FullAutoUnavailable })
        assertEquals("classic", vm.state.value.open!!.codeMode)
        job.cancel()
        vm.home()
    }

    @Test fun fullAutoApprovalShowsInlineAtOnce() = runTest {
        val f = FakeCode().apply { approver = true }
        f.session = f.session.copy(status = "idle", codeMode = "classic",
            codeModes = listOf("classic", "plan", "semi_auto", "full_auto"))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        vm.changeMode("full_auto", confirmed = true)
        runCurrent()
        var o = vm.state.value.open!!
        assertTrue(CodeApprovals.FULL_AUTO in o.pendingKeys)
        assertIs<CodeApprovalUi.CanDecide>(o.approvals[CodeApprovals.FULL_AUTO])
        vm.decide(CodeApprovals.FULL_AUTO, approve = true)
        runCurrent()
        assertEquals("full_auto", f.decisions.last().first)
        assertEquals("approve", f.decisions.last().second)
        f.session = f.session.copy(codeMode = "full_auto")
        f.live.send(ev("""{"seq":1,"type":"mode","from":"classic","to":"classic","code_mode":"full_auto"}"""))
        runCurrent()
        o = vm.state.value.open!!
        assertFalse(CodeApprovals.FULL_AUTO in o.pendingKeys)
        job.cancel()
        vm.home()
    }

    @Test fun fullAutoApprovalOnAnotherDeviceWaits() = runTest {
        val f = FakeCode().apply { approver = false }
        f.session = f.session.copy(status = "idle", codeMode = "classic",
            codeModes = listOf("classic", "plan", "semi_auto", "full_auto"))
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        vm.changeMode("full_auto", confirmed = true)
        runCurrent()
        val o = vm.state.value.open!!
        assertIs<CodeApprovalUi.WaitingPhone>(o.approvals[CodeApprovals.FULL_AUTO])
        job.cancel()
        vm.home()
    }

    @Test fun hostAccessApprovalShowsInlineAtOnce() = runTest {
        val f = FakeCode().apply { approver = true }
        f.session = f.session.copy(status = "idle")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        vm.requestHostAccess()
        runCurrent()
        var o = vm.state.value.open!!
        assertTrue(CodeNotice.HostAccessRequested in notices)
        assertTrue(CodeApprovals.HOST_ACCESS in o.pendingKeys)
        assertIs<CodeApprovalUi.CanDecide>(o.approvals[CodeApprovals.HOST_ACCESS])
        vm.decide(CodeApprovals.HOST_ACCESS, approve = true)
        runCurrent()
        assertEquals("host_access" to "approve", f.decisions.last().let { it.first to it.second })
        // the runner turns it on: the card goes away
        f.session = f.session.copy(hostAccess = io.github.enricof64.eri.shared.history.CodeHostAccess(state = "on"))
        f.live.send(ev("""{"seq":1,"type":"host_access","state":"on"}"""))
        runCurrent()
        o = vm.state.value.open!!
        assertFalse(CodeApprovals.HOST_ACCESS in o.pendingKeys)
        job.cancel()
        vm.home()
    }

    @Test fun hostAccessApprovalOnAnotherDeviceWaitsAndDeniedGoesAway() = runTest {
        val f = FakeCode().apply { approver = false }
        f.session = f.session.copy(status = "idle")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        vm.requestHostAccess()
        runCurrent()
        assertIs<CodeApprovalUi.WaitingPhone>(vm.state.value.open!!.approvals[CodeApprovals.HOST_ACCESS])
        vm.home()
        // decided elsewhere (denied): reopening shows no card
        val g = FakeCode().apply { approver = true }
        g.session = g.session.copy(status = "idle", approvals = mapOf("host_access" to "ap-old"))
        g.approvalStatus = "denied"
        val vm2 = CodeViewModel(g, { it.message ?: "?" })
        vm2.open("s1")
        runCurrent()
        assertFalse(CodeApprovals.HOST_ACCESS in vm2.state.value.open!!.pendingKeys)
        vm2.home()
    }

    @Test fun modeEventUpdatesTheBadge() = runTest {
        val f = FakeCode()
        f.session = f.session.copy(codeMode = "classic")
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        assertFalse(vm.state.value.open!!.hasPlan)
        f.live.send(ev("""{"seq":1,"type":"mode","from":"classic","to":"plan","code_mode":"plan"}"""))
        runCurrent()
        val o = vm.state.value.open!!
        assertEquals("plan", o.codeMode)
        assertTrue(o.hasPlan)
        vm.home()
    }

    /** A `risky_action` event (Full-auto, a destructive server command ran without a tap) is a snackbar. */
    @Test fun riskyActionEventIsASnackbar() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        val notices = mutableListOf<CodeNotice>()
        val job = backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.notices.collect { notices += it } }
        vm.open("s1")
        f.live.send(ev("""{"seq":1,"type":"risky_action","category":"host_exec","tool":"bash","what":"restart caddy","why":"certificate renewal"}"""))
        runCurrent()
        val n = notices.filterIsInstance<CodeNotice.RiskyAction>().single()
        assertEquals("restart caddy", n.what)
        job.cancel()
        vm.home()
    }
}

/** SPEC §138: internet after a private read — the session state, the card and the timeline. Fictional data only. */
class CodeNetSessionTest {
    @Test fun netAccessAndNetSessionDecode() {
        val s = BrainJson.decodeFromString(CodeSession.serializer(), """{"id":"s1","full_access":true,
            "net_access":{"state":"on","by":"app-phone","at":5},
            "pending_approvals":[{"request_id":"r1","reason":"network tool: guard","remember":true,"net_session":true}]}""")
        assertEquals("on", s.netAccess?.state)
        assertTrue(s.pendingApprovals.first().netSession)
        val old = BrainJson.decodeFromString(CodeSession.serializer(), """{"id":"s2","pending_approvals":[{"request_id":"r2"}]}""")
        assertNull(old.netAccess)
        assertFalse(old.pendingApprovals.first().netSession)
    }

    @Test fun liveApprovalKeepsRememberAndNetSession() {
        val live = CodeReducer.apply(CodeLive(), ev("""{"seq":1,"type":"approval_pending","request_id":"r1","reason":"x",
            "tool":"bash","args":"curl -q https://x.test","remember":true,"net_session":true}"""))
        assertTrue(live.pending.first().remember)
        assertTrue(live.pending.first().netSession)
    }

    @Test fun netAccessStepsHaveTheirRows() {
        val steps = listOf(
            ChatStep(id = "net-1", kind = "net_access", state = "on", text = "Internet allowed", status = "ok"),
            ChatStep(id = "net-2", kind = "net_access", state = "off", status = "ok"),
        ).fold(emptyList<ChatStep>()) { acc, st -> StepTimeline.apply(acc, st) }
        assertEquals(listOf(TimelineRow.NetAccess("net-1", true), TimelineRow.NetAccess("net-2", false)), StepTimeline.rows(steps))
    }
}
