// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.net.WorkApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.work.MyWork
import io.github.enricof64.eri.shared.work.ProjectHub
import io.github.enricof64.eri.shared.work.ProjectLink
import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.shared.work.TicketAttachment
import io.github.enricof64.eri.shared.work.TicketDraft
import io.github.enricof64.eri.shared.work.TicketDraftRules
import io.github.enricof64.eri.shared.work.TicketDraftSnapshot
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.shared.work.ActivityItem
import io.github.enricof64.eri.shared.work.FolderBrowse
import io.github.enricof64.eri.shared.work.ForgeView
import io.github.enricof64.eri.shared.work.ForgeRepo
import io.github.enricof64.eri.shared.work.ProjectActivity
import io.github.enricof64.eri.shared.work.ProjectStatus
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The Lavoro shell's pure rules and its client (SPEC §77). Fictional data only. */
class WorkTest {
    private val ws = "ws_01JAAAAAAAAAAAAAAAAAAAAAAA"
    private val tk = "tk_01JAAAAAAAAAAAAAAAAAAAAAA1"

    @Test
    fun dueFallsOnTheRightDay() {
        fun d(x: String?) = WorkRules.due(x, "2026-10-15", "2026-10-16", "2026-10-18")
        assertEquals(WorkRules.Due.OVERDUE, d("2026-10-14"))
        assertEquals(WorkRules.Due.TODAY, d("2026-10-15"))
        assertEquals(WorkRules.Due.TOMORROW, d("2026-10-16T00:00:00Z"))
        assertEquals(WorkRules.Due.SOON, d("2026-10-18"))
        assertEquals(WorkRules.Due.LATER, d("2026-11-01"))
        assertEquals(WorkRules.Due.NONE, d(null))
        assertEquals(WorkRules.Due.NONE, d("domani"))
    }

    @Test
    fun boardAndWorkflow() {
        val t = listOf(
            Ticket(id = "a", statusCategory = "started", updatedAt = "1"),
            Ticket(id = "b", statusCategory = "done"),
            Ticket(id = "c", statusCategory = "started", updatedAt = "2"),
            Ticket(id = "d", statusCategory = "review"),
        )
        val board = WorkRules.board(t).toMap()
        assertEquals(listOf("c", "a"), board["started"]!!.map { it.id })
        assertEquals(listOf("d"), board["review"]!!.map { it.id })
        assertTrue(board.values.flatten().none { it.id == "b" })
        assertEquals("todo", WorkRules.workflow(null).first { it.category == "unstarted" }.id)
    }

    @Test
    fun assignedAcrossSpacesDueFirstNoDuplicates() {
        val w = BrainJson.decodeFromString(MyWork.serializer(), """{"spaces":[
            {"space":{"id":"$ws","name":"Lavoro"},"counts":{"assigned":2},
             "assigned":[{"id":"x","key":"ACME-2","title":"B","due":null},{"id":"y","key":"ACME-1","title":"A","due":"2026-10-20"}],
             "due_soon":[{"id":"y"}],"in_review":[]}]}""")
        val a = WorkRules.assignedToMe(w, null)
        assertEquals(listOf("y", "x"), a.map { it.id })
        assertEquals(ws, a.first().spaceId)
        assertTrue(WorkRules.assignedToMe(w, "ws_other").isEmpty())
    }

    @Test
    fun problemsInWords() {
        assertEquals(WorkRules.Problem.CONFLICT, WorkRules.problem(409, "tickets.conflict"))
        assertEquals(WorkRules.Problem.OFFLINE, WorkRules.problem(0, "network"))
        assertEquals(WorkRules.Problem.NOT_FOUND, WorkRules.problem(404, "space.not_found"))
        assertEquals(WorkRules.Problem.FORBIDDEN, WorkRules.problem(403, "space.forbidden"))
        assertNull(WorkRules.problem(422, "tickets.bad_title"))
    }

    @Test
    fun reposAndFolders() {
        val links = listOf(
            ProjectLink("repo", "https://git.example/acme/app", role = "mirror"),
            ProjectLink("repo", "https://github.example/acme/app", role = "primary"),
            ProjectLink("note_folder", "Lavoro/Acme"),
        )
        val (p, m) = WorkRules.repos(links)
        assertEquals("https://github.example/acme/app", p!!.ref)
        assertEquals(1, m.size)
        assertEquals("Lavoro/Acme", WorkRules.folder(links, "note_folder"))
        assertNull(WorkRules.folder(links, "nextcloud_folder"))
    }

    @Test
    fun hubWithFailedSectionsStillDecodes() {
        val hub = BrainJson.decodeFromString(ProjectHub.serializer(), """{"space_id":"$ws",
            "project":{"id":"pr_1","name":"Acme","links":[]},
            "sections":{"tickets":{"open":3,"by_category":{"started":1}},"code":{"available":true,"forge":{"available":false,"reason":"no_connection"}}},
            "errors":{"docs":"timeout","chats":"error"},"partial":true}""")
        assertEquals(3, hub.sections.tickets!!.open)
        assertNull(hub.sections.docs)
        assertEquals("no_connection", hub.sections.code!!.forge!!.reason)
        assertTrue(hub.partial)
    }

    @Test
    fun workTicketLinks() {
        assertEquals(BrainRoute.WorkTicket(ws, tk), BrainRoute.parse("brain://work/$ws/tickets/$tk"))
        assertEquals(BrainRoute.WorkTicket(ws, tk), BrainRoute.parse("brain://work/tickets/$tk?space=$ws"))
        assertEquals(BrainRoute.WorkTicket(null, tk), BrainRoute.parse("brain://work/tickets/$tk"))
        assertTrue(BrainRoute.parse("brain://work/tickets/../x") is BrainRoute.Unknown)
    }

    @Test
    fun workProjectsAccess() {
        val pr = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
        assertEquals(BrainRoute.WorkProject(ws, pr), BrainRoute.parse("brain://work/$ws/projects/$pr"))
        assertEquals(BrainRoute.WorkProject(ws, pr), BrainRoute.parse("brain://work/projects/$pr?space=$ws"))
        assertEquals(BrainRoute.WorkProject(null, pr), BrainRoute.parse("brain://work/projects/$pr"))
        assertTrue(BrainRoute.parse("brain://work/projects/../x") is BrainRoute.Unknown)
    }

    @Test
    fun workProjectInvalidIds() {
        // Invalid project ID format
        assertTrue(BrainRoute.parse("brain://work/projects/invalid_id") is BrainRoute.Unknown)
        // A malformed space segment is not a link of ours (as for tickets); a malformed ?space= is dropped
        val pr = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
        assertTrue(BrainRoute.parse("brain://work/invalid_space/projects/$pr") is BrainRoute.Unknown)
        assertEquals(BrainRoute.WorkProject(null, pr), BrainRoute.parse("brain://work/projects/$pr?space=invalid_space"))
    }

    @Test
    fun clientSendsTheSpaceOnlyWhereTheHubWantsIt() = runTest {
        val seen = mutableListOf<Triple<String, String?, String?>>()
        val bodies = mutableListOf<String>()
        val engine = MockEngine { req ->
            seen += Triple(req.method.value + " " + req.url.encodedPath, req.headers["X-Brain-Space"], req.headers["If-Match"] ?: req.headers["Idempotency-Key"])
            if (req.method.value != "GET") bodies += req.body.toByteArray().decodeToString()
            respond("""{"id":"$tk","key":"ACME-1","version":3}""", HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
        }
        val api = WorkApi("https://brain.example", "sbmcp_alice", brainHttpClient(engine), ws)
        api.hub("pr_1")
        api.tickets(assignee = "me")
        api.update("ACME-1", TicketDraft(title = "Nuovo", version = 2))
        api.create("pr_1", TicketDraft(title = "Login lento"), "app-1")
        assertEquals(Triple("GET /v1/app/spaces/$ws/projects/pr_1/hub", ws, null), seen[0])
        assertEquals(Triple("GET /v1/app/spaces/$ws/tickets", null, null), seen[1])
        assertEquals(Triple("PATCH /v1/app/spaces/$ws/tickets/ACME-1", null, "2"), seen[2])
        assertEquals(Triple("POST /v1/app/spaces/$ws/projects/pr_1/tickets", null, "app-1"), seen[3])
        // a PATCH carries only what changed (no nulls that would clear fields)
        assertEquals("""{"title":"Nuovo","version":2}""", bodies[0])
        assertFailsWith<IllegalArgumentException> { WorkApi("https://brain.example", "t", brainHttpClient(engine), "personal:alice") }
    }

    @Test
    fun attachmentsDecodeAndSplit() {
        val t = BrainJson.decodeFromString(Ticket.serializer(), """{"id":"$tk","key":"ACME-1","attachments":[
            {"id":"ta_1","name":"login.png","mime":"image/png","size":2516582,"comment_id":null},
            {"id":"ta_2","name":"log.txt","mime":"text/plain","size":900,"comment_id":"tc_1"},
            {"id":"ta_3","name":"x.svg","mime":"image/svg+xml","size":10}]}""")
        assertEquals(listOf("ta_1", "ta_3"), WorkRules.ownFiles(t).map { it.id })
        assertEquals(listOf("ta_2"), WorkRules.commentFiles(t, "tc_1").map { it.id })
        assertTrue(t.attachments[0].isImage)
        assertTrue(!t.attachments[2].isImage)            // SVG is never shown in place
        assertEquals("2,4 MB", WorkRules.size(2516582))
        assertEquals("900 B", WorkRules.size(900))
        assertEquals("3 KB", WorkRules.size(3 * 1024 + 10))
        // an older server: no attachments field at all
        assertTrue(BrainJson.decodeFromString(Ticket.serializer(), """{"id":"x"}""").attachments.isEmpty())
    }

    @Test
    fun fileNamesAndInitials() {
        assertEquals("passwd", WorkRules.fileName("../../etc/passwd", null, "foto"))
        assertEquals("schermata.png", WorkRules.fileName("C:\\tmp\\schermata.png", "image/png", "foto"))
        assertEquals("env", WorkRules.fileName(".env", null, "foto"))
        assertEquals("foto-1.jpg", WorkRules.fileName(null, "image/jpeg", "foto-1"))
        assertEquals("foto-1.bin", WorkRules.fileName("  ", "application/x-foo", "foto-1"))
        assertEquals("AR", WorkRules.initials("Alice Rossi"))
        assertEquals("BO", WorkRules.initials("bob"))
        assertEquals("?", WorkRules.initials(null))
        assertEquals(WorkRules.Problem.FILE_TOO_LARGE, WorkRules.problem(413, "tickets.file_too_large"))
        assertEquals(WorkRules.Problem.TOO_MANY_FILES, WorkRules.problem(409, "tickets.too_many_attachments"))
    }

    @Test
    fun attachmentCallsCarryTheSpaceAndTheComment() = runTest {
        val seen = mutableListOf<Triple<String, String?, String>>()
        val engine = MockEngine { req ->
            val body = if (req.method.value == "POST") req.body.toByteArray().decodeToString() else ""
            seen += Triple(req.method.value + " " + req.url.encodedPath + (req.url.encodedQuery.takeIf { it.isNotBlank() }?.let { "?$it" } ?: ""),
                req.headers["X-Brain-Space"], body)
            when (req.method.value) {
                "GET" -> respond(byteArrayOf(1, 2, 3), HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "image/png"))
                else -> respond("""{"id":"ta_1","name":"shot.png","mime":"image/png","size":3,"comment_id":"tc_9"}""",
                    HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
            }
        }
        val api = WorkApi("https://brain.example", "sbmcp_alice", brainHttpClient(engine), ws)
        val a: TicketAttachment = api.upload("ACME-1", byteArrayOf(9, 9), "sh\"ot.png", "image/png", commentId = "tc_9")
        assertEquals("tc_9", a.commentId)
        assertEquals(listOf(1, 2, 3), api.attachment("ta_1", inline = true).map { it.toInt() })
        api.deleteAttachment("ta_1")
        assertEquals("POST /v1/app/spaces/$ws/tickets/ACME-1/attachments", seen[0].first)
        assertEquals(ws, seen[0].second)
        val form = seen[0].third
        assertTrue(Regex("name=\"?comment_id\"?").containsMatchIn(form) && "tc_9" in form, form)
        assertTrue("filename=\"shot.png\"" in form, form)       // no quote breaks the header
        assertEquals(Triple("GET /v1/app/spaces/$ws/attachments/ta_1?inline=1", ws, ""), seen[1])
        assertEquals("DELETE /v1/app/spaces/$ws/attachments/ta_1", seen[2].first)
        assertEquals(ws, seen[2].second)
    }

    @Test
    fun aRefusedUploadSaysWhy() = runTest {
        val engine = MockEngine {
            respond("""{"error":{"code":"tickets.file_too_large","message":"at most 20 MB per file"}}""",
                HttpStatusCode.PayloadTooLarge, headersOf(HttpHeaders.ContentType, "application/json"))
        }
        val api = WorkApi("https://brain.example", "sbmcp_alice", brainHttpClient(engine), ws)
        val e = assertFailsWith<io.github.enricof64.eri.shared.net.BrainApiException> { api.upload("ACME-1", byteArrayOf(1), "a.bin", "application/octet-stream") }
        assertEquals("tickets.file_too_large", e.code)
    }

    @Test
    fun eriOnATicket() {
        assertTrue(WorkRules.isEri("agent:eri"))
        assertTrue(!WorkRules.isEri("eri") && !WorkRules.isEri(null))
        assertEquals("12", WorkRules.prInput(" #12 "))
        assertEquals("7", WorkRules.prInput("7"))
        assertEquals("https://github.example/acme/app/pull/9", WorkRules.prInput("https://github.example/acme/app/pull/9"))
        assertEquals("https://forge.example/acme/app/pulls/3/files", WorkRules.prInput("https://forge.example/acme/app/pulls/3/files"))
        assertNull(WorkRules.prInput("0"))
        assertNull(WorkRules.prInput("PR tre"))
        assertNull(WorkRules.prInput("javascript:alert(1)"))
        assertNull(WorkRules.prInput("https://user:tok@github.example/acme/app/pull/9"))
        assertNull(WorkRules.prInput("https://github.example/acme/app/issues/9"))
        val st = BrainJson.decodeFromString(io.github.enricof64.eri.shared.work.EriStatus.serializer(), """{"ticket_id":"$tk",
            "assigned":true,"available":true,"working":false,"pr":"https://github.example/acme/app/pull/7",
            "session":{"id":"abc","status":"idle","can_open":true,"session_mode":"plan","plan_state":"proposed",
            "can_execute":true,"deep_link":"brain://code/abc"},"repo":{"url":"https://github.example/acme/app"}}""")
        assertTrue(st.session!!.canExecute && st.session!!.sessionMode == "plan")
        // who cannot open the session gets no id
        val hidden = BrainJson.decodeFromString(io.github.enricof64.eri.shared.work.EriStatus.serializer(),
            """{"available":false,"reason":"no_code_permission","working":true,"session":{"status":"running","working":true,"can_open":false}}""")
        assertNull(hidden.session!!.id)
        assertEquals("no_code_permission", hidden.reason)
        val t = BrainJson.decodeFromString(Ticket.serializer(), """{"id":"$tk","assignee":"agent:eri",
            "links":[{"kind":"code_session","ref":"abc","meta":{"deep_link":"brain://code/abc"}}]}""")
        assertEquals("code_session", t.links.single().kind)
    }

    @Test
    fun eriCallsCarryTheSpace() = runTest {
        val seen = mutableListOf<Triple<String, String?, String>>()
        val engine = MockEngine { req ->
            val body = if (req.method.value == "POST") req.body.toByteArray().decodeToString() else ""
            seen += Triple(req.method.value + " " + req.url.encodedPath, req.headers["X-Brain-Space"], body)
            val json = when {
                req.url.encodedPath.endsWith("/close-with-pr") -> """{"id":"$tk","status":"done","status_category":"done"}"""
                req.url.encodedPath.endsWith("/execute") -> """{"review":{"started":true}}"""
                req.method.value == "POST" -> """{"started":true,"session":{"id":"abc","status":"queued","can_open":true}}"""
                else -> """{"available":true}"""
            }
            respond(json, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
        }
        val api = WorkApi("https://brain.example", "sbmcp_alice", brainHttpClient(engine), ws)
        assertTrue(api.eri("ACME-1").available)
        assertEquals("abc", api.startEri("ACME-1", plan = true).session?.id)
        api.executePlan("ACME-1")
        assertEquals("done", api.closeWithPr("ACME-1", "12").statusCategory)
        assertEquals(listOf("GET", "POST", "POST", "POST").map { it }, seen.map { it.first.substringBefore(' ') })
        assertEquals("/v1/app/spaces/$ws/tickets/ACME-1/eri", seen[1].first.substringAfter(' '))
        assertTrue(seen.all { it.second == ws })
        assertTrue("\"plan\":true" in seen[1].third, seen[1].third)
        assertEquals("/v1/app/spaces/$ws/tickets/ACME-1/eri/execute", seen[2].first.substringAfter(' '))
        assertTrue("\"pr\":\"12\"" in seen[3].third, seen[3].third)
    }

    @Test
    fun forgeRepoWithForkAndParentDecodes() {
        val repo = BrainJson.decodeFromString(ForgeRepo.serializer(), """{
            "full_name":"alice/fork",
            "default_branch":"main",
            "fork":true,
            "forks_count":3,
            "stars":5,
            "parent":{"full_name":"upstream/repo","url":"https://git/upstream/repo","default_branch":"main"},
            "url":"https://git/alice/fork"
        }""")
        assertTrue(repo.fork)
        assertEquals(3, repo.forksCount)
        assertEquals(5, repo.stars)
        assertEquals("upstream/repo", repo.parent?.fullName)
    }

    @Test
    fun forgeViewWithCommitsAndUpstreamDecodes() {
        val view = BrainJson.decodeFromString(ForgeView.serializer(), """{
            "available":true,
            "provider":"github",
            "repo":{"full_name":"user/repo","url":"https://github.com/user/repo"},
            "commits":[
                {"sha":"abc123","short":"abc123","message":"Fix bug","author":"Alice","date":"2026-10-27","url":"https://github.com/user/repo/commit/abc123"}
            ],
            "forks":[
                {"full_name":"bob/fork","url":"https://github.com/bob/fork","owner":"bob","default_branch":"main","updated_at":"2026-10-26"}
            ],
            "upstream":{"full_name":"upstream/repo","url":"https://github.com/upstream/repo","default_branch":"main","ahead_by":5,"behind_by":2}
        }""")
        assertEquals(1, view.commits.size)
        assertEquals("abc123", view.commits[0].sha)
        assertEquals(1, view.forks.size)
        assertEquals("bob/fork", view.forks[0].fullName)
        assertEquals("upstream/repo", view.upstream?.fullName)
        assertEquals(5, view.upstream?.aheadBy)
        assertEquals(2, view.upstream?.behindBy)
    }

    @Test
    fun folderBrowseDecodes() {
        val browse = BrainJson.decodeFromString(FolderBrowse.serializer(), """{
            "kind":"nextcloud_folder",
            "path":"/Work",
            "parent":"/",
            "ok":true,
            "folders":[
                {"name":"Projects","path":"/Work/Projects"},
                {"name":"Notes","path":"/Work/Notes","notes":3}
            ]
        }""")
        assertEquals("nextcloud_folder", browse.kind)
        assertEquals("/Work", browse.path)
        assertEquals("/", browse.parent)
        assertTrue(browse.ok)
        assertEquals(2, browse.folders.size)
        assertEquals("Projects", browse.folders[0].name)
        assertEquals(3, browse.folders[1].notes)
    }

    @Test
    fun projectStatusDecodes() {
        val status = BrainJson.decodeFromString(ProjectStatus.serializer(), """{
            "space_id":"$ws",
            "project_id":"pr_1",
            "available":true,
            "text":"Backend API is stable.",
            "generated_at":"2026-10-27T10:00:00Z",
            "stale":false,
            "refreshing":false
        }""")
        assertEquals(ws, status.spaceId)
        assertEquals("pr_1", status.projectId)
        assertTrue(status.available)
        assertEquals("Backend API is stable.", status.text)
        assertEquals("2026-10-27T10:00:00Z", status.generatedAt)
        assertFalse(status.stale)
        assertFalse(status.refreshing)
    }

    @Test
    fun projectStatusWithErrorDecodes() {
        val status = BrainJson.decodeFromString(ProjectStatus.serializer(), """{
            "space_id":"$ws",
            "project_id":"pr_1",
            "available":false,
            "error":"no_code_permission"
        }""")
        assertEquals(ws, status.spaceId)
        assertFalse(status.available)
        assertNull(status.text)
        assertEquals("no_code_permission", status.error)
    }

    @Test
    fun activityItemDecodes() {
        val item = BrainJson.decodeFromString(ActivityItem.serializer(), """{
            "kind":"ticket_created",
            "at":"2026-10-27T10:00:00Z",
            "actor":"alice",
            "actor_kind":"person",
            "title":"Login broken",
            "ref":"ACME-42",
            "url":"https://brain.example/space/project/tickets/ACME-42"
        }""")
        assertEquals("ticket_created", item.kind)
        assertEquals("2026-10-27T10:00:00Z", item.at)
        assertEquals("alice", item.actor)
        assertEquals("person", item.actorKind)
        assertNull(item.forWhom)
        assertEquals("Login broken", item.title)
        assertEquals("ACME-42", item.ref)
    }

    @Test
    fun activityItemWithAgentDecodes() {
        val item = BrainJson.decodeFromString(ActivityItem.serializer(), """{
            "kind":"ticket_comment",
            "at":"2026-10-27T11:00:00Z",
            "actor":"eri",
            "actor_kind":"agent",
            "for":"ACME-42",
            "title":"Here is a suggestion.",
            "url":"https://brain.example/space/project/tickets/ACME-42"
        }""")
        assertEquals("ticket_comment", item.kind)
        assertEquals("agent", item.actorKind)
        assertEquals("ACME-42", item.forWhom)
    }

    @Test
    fun projectActivityDecodes() {
        val activity = BrainJson.decodeFromString(ProjectActivity.serializer(), """{
            "space_id":"$ws",
            "project_id":"pr_1",
            "items":[
                {"kind":"ticket_created","at":"2026-10-27T10:00:00Z","actor":"alice","actor_kind":"person","title":"New ticket","ref":"ACME-1"},
                {"kind":"commit","at":"2026-10-27T09:00:00Z","actor":"bob","actor_kind":"person","title":"Fix bug","ref":"abc123"}
            ],
            "next":"2026-10-27T08:00:00Z",
            "partial":false
        }""")
        assertEquals(ws, activity.spaceId)
        assertEquals("pr_1", activity.projectId)
        assertEquals(2, activity.items.size)
        assertEquals("ticket_created", activity.items[0].kind)
        assertEquals("alice", activity.items[0].actor)
        assertEquals("commit", activity.items[1].kind)
        assertEquals("2026-10-27T08:00:00Z", activity.next)
        assertFalse(activity.partial)
    }

    @Test
    fun projectActivityWithErrorsDecodes() {
        val activity = BrainJson.decodeFromString(ProjectActivity.serializer(), """{
            "space_id":"$ws",
            "project_id":"pr_1",
            "items":[],
            "errors":{"forge":"connection_timeout"},
            "partial":true
        }""")
        assertTrue(activity.errors.containsKey("forge"))
        assertTrue(activity.partial)
    }

    @Test
    fun goalsDecodeAndProgress() {
        val g = BrainJson.decodeFromString(io.github.enricof64.eri.shared.work.GoalList.serializer(), """{
            "project_id":"pr_1",
            "goals":[
                {"id":"tg_1","project_id":"pr_1","title":"Launch v2","description":"Ship the new UI","target_date":"2026-11-30","status":"active","position":0,"progress":{"done":3,"total":5}},
                {"id":"tg_2","project_id":"pr_1","title":"Fix bugs","description":"","target_date":null,"status":"done","position":1,"progress":{"done":12,"total":12}}
            ],
            "can_edit":true,
            "can_delete":true,
            "max_goals":5}""")
        assertEquals(2, g.goals.size)
        assertEquals("Launch v2", g.goals[0].title)
        assertEquals(3, g.goals[0].progress.done)
        assertEquals(5, g.goals[0].progress.total)
        assertTrue(g.canEdit)
        assertEquals(0.6f, io.github.enricof64.eri.shared.work.WorkProjectRules.goalFraction(g.goals[0]))
        assertEquals(1.0f, io.github.enricof64.eri.shared.work.WorkProjectRules.goalFraction(g.goals[1]))
        assertEquals("3/5", io.github.enricof64.eri.shared.work.WorkProjectRules.goalLabel(g.goals[0]))
    }

    @Test
    fun routinesDecodeAndSchedule() {
        val r = BrainJson.decodeFromString(io.github.enricof64.eri.shared.work.RoutineList.serializer(), """{
            "routines":[
                {"id":"rt_1","name":"Daily standup","schedule":{"kind":"daily","time":"09:00"},"cron":"0 9 * * *","enabled":true,"next_run":"2026-10-28T09:00:00Z","last_status":"success","template":{"title":"Standup"},"created_at":"2026-10-27T00:00:00Z"},
                {"id":"rt_2","name":"Weekly report","schedule":{"kind":"weekly","time":"17:00","days":["mon"]},"cron":"0 17 * * 1","enabled":false,"template":{"title":"Weekly status"}}
            ],
            "can_edit":true}""")
        assertEquals(2, r.routines.size)
        assertEquals("Daily standup", r.routines[0].name)
        assertTrue(r.routines[0].enabled)
        assertFalse(r.routines[1].enabled)
        assertTrue(r.canEdit)
    }

    @Test
    fun budgetViewDecodes() {
        val b = BrainJson.decodeFromString(io.github.enricof64.eri.shared.work.BudgetView.serializer(), """{
            "space_id":"$ws",
            "project_id":"pr_1",
            "month":"2026-10",
            "usage":{"input":50000,"output":12000,"tokens":62000,"amount":2.50,"currency":"USD","seconds":120.0,"runs":5},
            "by_model":[
                {"model":"gpt-4","paid":true,"input":40000,"output":10000,"tokens":50000,"amount":2.00,"seconds":100.0},
                {"model":"qwen38","paid":false,"input":10000,"output":2000,"tokens":12000,"amount":0.0,"seconds":20.0}
            ],
            "by_source":{"code":45000,"routine":17000},
            "limits":{"monthly_tokens":100000,"monthly_amount":5.0,"currency":"USD","alert_pct":80,"hard_stop":false},
            "state":"ok",
            "override":false,
            "can_manage":true}""")
        assertEquals(ws, b.spaceId)
        assertEquals(62000, b.usage.tokens)
        assertEquals(2, b.byModel.size)
        assertEquals("gpt-4", b.byModel[0].model)
        assertTrue(b.byModel[0].paid)
        assertEquals(100000, b.limits.monthlyTokens)
        assertEquals(0.62f, io.github.enricof64.eri.shared.work.WorkProjectRules.budgetFraction(b))
        assertEquals("62k", io.github.enricof64.eri.shared.work.WorkProjectRules.formatTokens(62000))
        assertEquals("1,2M", io.github.enricof64.eri.shared.work.WorkProjectRules.formatTokens(1_200_000))
    }

    @Test
    fun ticketWithGoalDecodes() {
        val t = BrainJson.decodeFromString(Ticket.serializer(), """{
            "id":"$tk",
            "key":"ACME-5",
            "title":"Implement goals",
            "goal_id":"tg_1",
            "goal":{"id":"tg_1","title":"Ship v2","description":"","status":"active","target_date":"2026-11-30"}}""")
        assertEquals("tg_1", t.goalId)
        assertEquals("Ship v2", t.goal?.title)
    }

    @Test
    fun routineActivityDecodes() {
        val item = BrainJson.decodeFromString(ActivityItem.serializer(), """{
            "kind":"routine_run",
            "at":"2026-10-27T10:00:00Z",
            "actor":"eri",
            "actor_kind":"agent",
            "for":"ACME-42",
            "title":"Daily standup · ACME-42",
            "ref":"ACME-42"}""")
        assertEquals("routine_run", item.kind)
        assertEquals("agent", item.actorKind)
        assertEquals("ACME-42", item.forWhom)
    }

    @Test
    fun projectStatusAndActivityCallsCarryTheSpace() = runTest {
        val seen = mutableListOf<Triple<String, String?, String>>()
        val engine = MockEngine { req ->
            seen += Triple(req.method.value + " " + req.url.encodedPath + (req.url.encodedQuery.takeIf { it.isNotBlank() }?.let { "?$it" } ?: ""),
                req.headers["X-Brain-Space"], "")
            val json = when {
                req.url.encodedPath.endsWith("/status/refresh") -> """{"space_id":"$ws","project_id":"pr_1","available":true,"text":"Updated","generated_at":"2026-10-27T11:00:00Z"}"""
                req.url.encodedPath.endsWith("/status") -> """{"space_id":"$ws","project_id":"pr_1","available":true,"text":"All good","generated_at":"2026-10-27T10:00:00Z"}"""
                else -> """{"space_id":"$ws","project_id":"pr_1","items":[],"next":null}"""
            }
            respond(json, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
        }
        val api = WorkApi("https://brain.example", "sbmcp_alice", brainHttpClient(engine), ws)
        val status = api.projectStatus("pr_1")
        assertEquals("All good", status.text)
        assertEquals(ws, api.projectActivity("pr_1").spaceId)
        val refreshed = api.refreshProjectStatus("pr_1")
        assertEquals("Updated", refreshed.text)
        assertTrue(seen.all { it.second == ws })
    }

    // ── ticket draft (SPEC ticket #46) ───────────────────────────────────────

    @Test
    fun ticketDraftKeyIsOnePerSpaceAndFixedProjectOrThePicker() {
        assertEquals("draft:$ws:pr_1", TicketDraftRules.key(ws, "pr_1"))
        assertEquals("draft:$ws:picker", TicketDraftRules.key(ws, null))
        assertFalse(TicketDraftRules.key(ws, "pr_1") == TicketDraftRules.key(ws, "pr_2"))
        assertFalse(TicketDraftRules.key(ws, "pr_1") == TicketDraftRules.key("ws_other", "pr_1"))
    }

    @Test
    fun ticketDraftIsBlankOnlyWithNoTitleAndNoBody() {
        assertTrue(TicketDraftRules.isBlank(TicketDraftSnapshot()))
        assertTrue(TicketDraftRules.isBlank(TicketDraftSnapshot(title = "  ", body = "")))
        // picker defaults alone (type/priority set, nothing typed) are still blank
        assertTrue(TicketDraftRules.isBlank(TicketDraftSnapshot(type = "bug", priority = "high")))
        assertFalse(TicketDraftRules.isBlank(TicketDraftSnapshot(title = "Fix the thing")))
        assertFalse(TicketDraftRules.isBlank(TicketDraftSnapshot(body = "Steps to repro…")))
    }

    @Test
    fun ticketDraftSnapshotRoundTripsThroughJson() {
        val d = TicketDraftSnapshot(projectId = "pr_1", title = "Fix", body = "Steps", type = "bug", priority = "high", assignToMe = false, due = "2026-11-03")
        val json = BrainJson.encodeToString(TicketDraftSnapshot.serializer(), d)
        assertEquals(d, BrainJson.decodeFromString(TicketDraftSnapshot.serializer(), json))
    }

    @Test
    fun projectAndWikiLinksCarryOnlyIds() {
        val pr = "pr_01J0000000000000000000000Z"
        assertEquals(BrainRoute.Project(pr, "wiki"), BrainRoute.parse("brain://project/$pr?section=wiki"))
        assertEquals(BrainRoute.Project(pr, null), BrainRoute.parse("brain://project/$pr?section=evil"))
        assertTrue(BrainRoute.parse("brain://project/../x") is BrainRoute.Unknown)
        assertEquals(BrainRoute.Wiki("01J0000000000000000000000Z"), BrainRoute.parse("brain://wiki/01J0000000000000000000000Z"))
        assertTrue(BrainRoute.parse("brain://wiki/not-an-id") is BrainRoute.Unknown)
    }
}
