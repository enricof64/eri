// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceList
import io.github.enricof64.eri.shared.spaces.SpaceMember
import io.github.enricof64.eri.shared.spaces.SpaceMemberList
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceProjectList
import io.github.enricof64.eri.shared.work.CodePrimary
import io.github.enricof64.eri.shared.work.ForgeRepo
import io.github.enricof64.eri.shared.work.ForgeView
import io.github.enricof64.eri.shared.work.HeldComment
import io.github.enricof64.eri.shared.work.HeldComments
import io.github.enricof64.eri.shared.work.HubChat
import io.github.enricof64.eri.shared.work.HubChats
import io.github.enricof64.eri.shared.work.HubProject
import io.github.enricof64.eri.shared.work.HubSections
import io.github.enricof64.eri.shared.work.HubTickets
import io.github.enricof64.eri.shared.work.MyWork
import io.github.enricof64.eri.shared.work.MyWorkCounts
import io.github.enricof64.eri.shared.work.MyWorkSpace
import io.github.enricof64.eri.shared.work.ProjectCode
import io.github.enricof64.eri.shared.work.ProjectHub
import io.github.enricof64.eri.shared.work.ProjectStatus
import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.shared.work.TicketCan
import io.github.enricof64.eri.shared.work.TicketComment
import io.github.enricof64.eri.shared.work.TicketList
import io.github.enricof64.eri.shared.work.TicketProject
import io.github.enricof64.eri.shared.work.WorkSpaceRef
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.datetime.DatePeriod
import kotlinx.datetime.TimeZone
import kotlinx.datetime.plus
import kotlinx.datetime.todayIn
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.HistoryProjectList
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFileProject
import io.github.enricof64.eri.shared.work.ArchitectureView
import kotlin.time.Clock

/**
 * DEBUG SEAM (SPEC 681.6): a scripted server for the Lavoro lens, so the simulator can show Oggi, Progetti and Ticket with no
 * server and no account (`-eriDevWorkFixture YES` in `:app-ios-brain`). It is an HTTP engine, not a fake view model: the real
 * [WorkViewModel], `WorkApi` and parsers run on it, so the shot also proves the wire shapes. Two work spaces, invented people.
 * Writes (`POST/PATCH/PUT`) answer 404: the fixture is read-only.
 */
object WorkFixture {
    const val USER = "sample"
    const val WS = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    const val WS2 = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4"
    /** A ticket id in the shape the links use (`brain://work/<space>/tickets/<id>`). */
    const val T1 = "tk_01HZY3K4M5N6P7Q8R9S0T1V2W6"
    const val PR = "pr_01HZY3K4M5N6P7Q8R9S0T1V2W5"

    private val can = TicketCan(edit = true, close = true, delete = true, comment = true)
    private val project = TicketProject(PR, "APP", "app", "Mobile app")
    private fun today() = Clock.System.todayIn(TimeZone.UTC)
    private fun due(plus: Int) = today().plus(DatePeriod(days = plus)).toString()

    private fun ticket(id: String, key: String, title: String, status: String, cat: String, prio: String = "none", due: String? = null, assignee: String? = USER) =
        Ticket(id = id, key = key, title = title, status = status, statusCategory = cat, priority = prio, due = due, assignee = assignee,
            project = project, updatedAt = "2026-11-02T09:30:00Z", can = can, spaceId = WS)

    private val tickets get() = listOf(
        ticket(T1, "APP-12", "Fix the login redirect", "in_progress", "started", "high", due(0)),
        ticket("t2", "APP-14", "Write the release notes", "todo", "unstarted", "medium", due(2)),
        ticket("t3", "APP-9", "Review the sync PR", "in_review", "review", "urgent", due(-1)),
        ticket("t4", "APP-20", "Plan the next sprint", "backlog", "unstarted", assignee = null),
        ticket("t5", "APP-3", "Dark mode on the settings page", "done", "done"),
    )
    private val quote = Ticket(id = "s1", key = "STU-1", title = "Quote for the client", status = "todo", statusCategory = "unstarted",
        project = TicketProject("pr_q", "STU", "q", "Quotes"), assignee = USER, spaceId = WS2, can = can)

    private val repoLink = buildJsonObject {
        put("kind", JsonPrimitive("repo")); put("ref", JsonPrimitive("https://github.com/acme/app")); put("role", JsonPrimitive("primary"))
    }
    private val projects = listOf(
        SpaceProject(PR, "Mobile app", "app", "APP", "The Acme app", hasRepo = true, links = listOf(repoLink)),
        SpaceProject("pr_site", "Website", "site", "WEB"),
    )
    private val code = ProjectCode(
        available = true, eriCode = true, primary = CodePrimary("https://github.com/acme/app", "github", "acme", "app"),
        forge = ForgeView(available = true, provider = "github", repo = ForgeRepo(fullName = "acme/app", defaultBranch = "main", url = "https://github.com/acme/app", openIssues = 4, stars = 12)),
    )

    private fun hub(): ProjectHub {
        val t = tickets
        return ProjectHub(
            spaceId = WS, project = HubProject(PR, "Mobile app", "app", "APP", "The Acme app", "active", hasRepo = true),
            sections = HubSections(
                tickets = HubTickets(open = 4, byCategory = mapOf("started" to 1, "unstarted" to 2, "review" to 1), assignedToMe = t.take(2), recent = t),
                chats = HubChats(conversations = listOf(HubChat("c1", "Release plan", "project", USER, 1.7e9), HubChat("c2", "Login bug", "private", USER, 1.7e9))),
                code = code,
            ),
        )
    }

    private fun myWork(): MyWork {
        val t = tickets
        return MyWork(listOf(
            MyWorkSpace(WorkSpaceRef(WS, "Acme"), MyWorkCounts(assigned = 3, urgent = 1, dueSoon = 2, inReview = 1),
                assigned = t.take(2), dueSoon = t.take(2), inReview = listOf(t[2])),
            MyWorkSpace(WorkSpaceRef(WS2, "Studio"), MyWorkCounts(assigned = 1), assigned = listOf(quote)),
        ))
    }

    private fun <T> json(ser: KSerializer<T>, v: T) = BrainJson.encodeToString(ser, v)

    private fun files() = CodeFileList(
        project = CodeFileProject(PR, "Mobile app"), folders = listOf("app"), folder = "app", path = "",
        entries = listOf(
            CodeFileEntry(name = "src", path = "src", kind = "dir"),
            CodeFileEntry(name = "docs", path = "docs", kind = "dir"),
            CodeFileEntry(name = "README.md", path = "README.md", size = 46, mime = "text/markdown"),
            CodeFileEntry(name = "build.gradle.kts", path = "build.gradle.kts", size = 812, mime = "text/plain"),
        ),
    )

    /** The architecture page: static, with one line of script to show that JavaScript runs in the sandbox. */
    private const val ARCH_HTML = "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><body style='font:16px -apple-system;margin:16px;background:#f4f4f2'>" +
        "<h3>Architecture</h3><div style='display:flex;gap:10px;align-items:center'><b style='padding:10px;background:#dcd8f0;border-radius:10px'>app</b>&rarr;" +
        "<b style='padding:10px;background:#d7ece6;border-radius:10px'>api</b>&rarr;<b style='padding:10px;background:#f3e4c8;border-radius:10px'>db</b></div>" +
        "<p id=js>JavaScript off</p><script>document.getElementById('js').textContent='JavaScript on (sandbox)'</script>"

    /** The body for [path] (the part after the host) of a GET, or null = unknown (404). */
    fun answer(path: String): String? {
        val p = path.trimEnd('/')
        val inWs = p.startsWith("/v1/app/spaces/$WS/")
        val inWs2 = p.startsWith("/v1/app/spaces/$WS2/")
        val t = tickets
        return when {
            p == "/v1/app/spaces" -> json(SpaceList.serializer(), SpaceList(
                listOf(Space("personal:sample", "personal", "Personale"), Space(WS, "work", "Acme"), Space(WS2, "work", "Studio")), enabled = true))
            p == "/v1/app/chat/prefs" -> """{"work_mode":true}"""
            p == "/v1/app/me/work" -> json(MyWork.serializer(), myWork())
            p == "/v1/app/spaces/$WS/projects" -> json(SpaceProjectList.serializer(), SpaceProjectList(projects))
            p == "/v1/app/spaces/$WS2/projects" -> json(SpaceProjectList.serializer(), SpaceProjectList(listOf(SpaceProject("pr_q", "Quotes", "q", "STU"))))
            p == "/v1/app/spaces/$WS/tickets" -> json(TicketList.serializer(), TicketList(t))
            p == "/v1/app/spaces/$WS2/tickets" -> json(TicketList.serializer(), TicketList(listOf(quote)))
            inWs && p.substringAfterLast('/') in t.map { it.key } + t.map { it.id } -> {
                val ref = p.substringAfterLast('/')
                val base = t.first { it.key == ref || it.id == ref }
                json(Ticket.serializer(), base.copy(
                    body = "After the login the app goes back to the start screen.\n\n- check the deep link\n- check the token refresh",
                    comments = listOf(TicketComment("cm1", "robin", body = "Reproduced on Android 14.", createdAt = "2026-11-02T10:00:00Z")),
                ))
            }
            inWs && p.endsWith("/sync/held") -> json(HeldComments.serializer(), HeldComments(listOf(
                HeldComment("hc1", T1, PR, "APP-12", "Fix the login redirect", "I looked at it.", "ERI"))))
            inWs2 && p.endsWith("/sync/held") -> json(HeldComments.serializer(), HeldComments())
            inWs && p == "/v1/app/spaces/$WS/projects/$PR/hub" -> json(ProjectHub.serializer(), hub())
            inWs && p == "/v1/app/spaces/$WS/projects/$PR/code" -> json(ProjectCode.serializer(), code)
            inWs && p == "/v1/app/spaces/$WS/projects/$PR/status" -> json(ProjectStatus.serializer(),
                ProjectStatus(WS, PR, available = true, text = "Login redirect fixed, sync PR waiting for review.", generatedAt = "2026-11-02T09:00:00Z"))
            p == "/v1/app/spaces/$WS/projects/$PR/architecture" -> json(ArchitectureView.serializer(), ArchitectureView(available = true, level = "services", repo = "acme/app", mermaid = "graph LR; app-->api"))
            p == "/v1/app/spaces/$WS/projects/$PR/architecture/render" -> ARCH_HTML
            p == "/v1/code/projects/$PR/files" -> json(CodeFileList.serializer(), files())
            p == "/v1/code/projects/$PR/file" -> "# Mobile app\n\nThe Acme app.\n\n- login\n- sync\n"
            p == "/v1/history/projects" -> json(HistoryProjectList.serializer(), HistoryProjectList(listOf(
                HistoryProject(id = "pf-app", name = "Mobile app", brainProjectId = PR, spaceId = WS))))
            p == "/v1/app/spaces/$WS/members" -> json(SpaceMemberList.serializer(),
                SpaceMemberList(listOf(SpaceMember(USER, "Dev Sample", "owner"), SpaceMember("robin", "Robin Lee", "member"))))
            else -> null
        }
    }

    /** The engine for [io.github.enricof64.eri.shared.net.brainHttpClient]. */
    fun engine(): MockEngine = MockEngine { req ->
        val body = if (req.method == HttpMethod.Get) answer(req.url.encodedPath) else null
        if (body != null) respond(body, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
        else respond("""{"detail":"not in the fixture"}""", HttpStatusCode.NotFound, headersOf(HttpHeaders.ContentType, "application/json"))
    }
}
