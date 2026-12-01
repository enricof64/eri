// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceMember
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.work.CodePrimary
import io.github.enricof64.eri.shared.work.ForgeCommit
import io.github.enricof64.eri.shared.work.ForgePull
import io.github.enricof64.eri.shared.work.ForgeRepo
import io.github.enricof64.eri.shared.work.ForgeRun
import io.github.enricof64.eri.shared.work.ForgeView
import io.github.enricof64.eri.shared.work.HeldComment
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
import io.github.enricof64.eri.shared.work.TicketProject
import io.github.enricof64.eri.shared.work.WorkSpaceRef
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.brainshell.work.Part
import io.github.enricof64.eri.brainshell.work.ProjectPage
import io.github.enricof64.eri.brainshell.work.ProjectTab
import io.github.enricof64.eri.brainshell.work.TicketSheet
import io.github.enricof64.eri.brainshell.work.WorkEri
import io.github.enricof64.eri.brainshell.work.WorkMore
import io.github.enricof64.eri.brainshell.work.WorkProjects
import io.github.enricof64.eri.brainshell.work.WorkShell
import io.github.enricof64.eri.brainshell.work.WorkTickets
import io.github.enricof64.eri.brainshell.work.WorkToday
import io.github.enricof64.eri.brainshell.work.WorkUi
import io.github.enricof64.eri.brainshell.work.WorkViewModel
import io.github.enricof64.eri.brainshell.work.LocalWorkHost
import io.github.enricof64.eri.ui.work.AndroidWorkHost
import io.github.enricof64.eri.ui.work.androidWorkScreens
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.JsonElement
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.LocalDate

/**
 * ERI Brain's Lavoro (SPEC 620): the shell on two work spaces, and each of its screens on invented data pushed into the view models
 * (`WorkViewModel.preview`; the screens load on their own and fail without a server, so the fixture is put back until the shot).
 * The dates of the tickets are relative to today (the due labels read the clock); the «updated» times are fixed old dates, which
 * Android shows as a date, not as «2 hours ago».
 */
object WorkFx {
    const val WS = "ws_acme"
    const val WS2 = "ws_studio"
    const val PR = "pr_app"
    val space = Space(WS, "work", "Acme")
    val space2 = Space(WS2, "work", "Studio")
    private fun d(plus: Long) = LocalDate.now().plusDays(plus).toString()
    private val project = TicketProject(PR, "APP", "app", "Mobile app")
    private val can = TicketCan(edit = true, close = true, delete = true, comment = true)

    private fun ticket(id: String, key: String, title: String, status: String, cat: String, prio: String = "none", due: String? = null, assignee: String? = "sample") =
        Ticket(id = id, key = key, title = title, status = status, statusCategory = cat, priority = prio, due = due, assignee = assignee,
            project = project, updatedAt = "2026-11-02T09:30:00Z", can = can, spaceId = WS)

    val tickets = listOf(
        ticket("t1", "APP-12", "Fix the login redirect", "in_progress", "started", "high", d(0)),
        ticket("t2", "APP-14", "Write the release notes", "todo", "unstarted", "medium", d(2)),
        ticket("t3", "APP-9", "Review the sync PR", "in_review", "review", "urgent", d(-1)),
        ticket("t4", "APP-20", "Plan the next sprint", "backlog", "unstarted", assignee = null),
        ticket("t5", "APP-3", "Dark mode on the settings page", "done", "done"),
    )

    private val links: List<JsonElement> = listOf(
        buildJsonObject { put("kind", JsonPrimitive("repo")); put("ref", JsonPrimitive("https://github.com/acme/app")); put("role", JsonPrimitive("primary")) },
    )
    val projects = listOf(
        SpaceProject(PR, "Mobile app", "app", "APP", "The Acme app", hasRepo = true, links = links),
        SpaceProject("pr_site", "Website", "site", "WEB"),
    )

    private val forge = ForgeView(
        available = true, provider = "github",
        repo = ForgeRepo(fullName = "acme/app", defaultBranch = "main", url = "https://github.com/acme/app", openIssues = 4, stars = 12),
        pulls = listOf(ForgePull(41, "Sync the offline queue", author = "robin", url = "https://github.com/acme/app/pull/41"), ForgePull(42, "Bump the SDK", draft = true, author = "sam")),
        ci = listOf(ForgeRun("build", "completed", "failure", "main", "https://github.com/acme/app/actions/runs/1")),
        ciAvailable = true,
        commits = listOf(ForgeCommit("a1b2c3d4e5", "a1b2c3d", "Fix the redirect after login", "robin", "2026-11-02T08:00:00Z", "https://github.com/acme/app/commit/a1b2c3d")),
    )
    val code = ProjectCode(available = true, eriCode = true, primary = CodePrimary("https://github.com/acme/app", "github", "acme", "app"), forge = forge)

    private val hub = ProjectHub(
        spaceId = WS,
        project = HubProject(PR, "Mobile app", "app", "APP", "The Acme app", "active", hasRepo = true),
        sections = HubSections(
            tickets = HubTickets(open = 4, byCategory = mapOf("started" to 1, "unstarted" to 2, "review" to 1), assignedToMe = tickets.take(2), recent = tickets),
            chats = HubChats(conversations = listOf(HubChat("c1", "Release plan", "project", "sample", 1.7e9), HubChat("c2", "Login bug", "private", "sample", 1.7e9))),
            code = code,
        ),
    )

    private val members = listOf(SpaceMember("sample", "Dev Sample", "owner"), SpaceMember("robin", "Robin Lee", "member"))

    fun ui() = WorkUi(
        myWork = Part(MyWork(listOf(MyWorkSpace(WorkSpaceRef(WS, "Acme"), MyWorkCounts(assigned = 3, urgent = 1, dueSoon = 2, inReview = 1),
            assigned = tickets.take(2), dueSoon = tickets.take(2), inReview = listOf(tickets[2]))))),
        projects = Part(projects),
        allOpen = Part(tickets.filter { it.open }),
        mine = Part(tickets.take(3)),
        hubs = mapOf(PR to Part(hub)),
        code = mapOf(PR to code),
        projectTickets = mapOf(PR to Part(tickets.filter { it.open })),
        members = members,
        held = listOf(HeldComment("hc1", "t1", PR, "APP-12", "Fix the login redirect", "I looked at it.", "ERI")),
        status = mapOf(PR to Part(ProjectStatus(WS, PR, available = true, text = "Login redirect fixed, sync PR waiting for review.", generatedAt = "2026-11-02T09:00:00Z"))),
        ticket = Part(tickets[0].copy(
            body = "After the login the app goes back to the start screen.\n\n- check the deep link\n- check the token refresh",
            comments = listOf(TicketComment("cm1", "robin", body = "Reproduced on Android 14.", createdAt = "2026-11-02T10:00:00Z")),
        )),
    )

    fun ui2() = WorkUi(
        myWork = Part(MyWork(listOf(MyWorkSpace(WorkSpaceRef(WS2, "Studio"), MyWorkCounts(assigned = 1),
            assigned = listOf(Ticket(id = "s1", key = "STU-1", title = "Quote for the client", status = "todo", statusCategory = "unstarted", project = TicketProject("pr_q", "STU", "q", "Quotes"), assignee = "sample")))))),
        projects = Part(listOf(SpaceProject("pr_q", "Quotes", "q", "STU"))),
        allOpen = Part(listOf(Ticket(id = "s1", key = "STU-1", title = "Quote for the client", status = "todo", statusCategory = "unstarted", project = TicketProject("pr_q", "STU", "q", "Quotes"), spaceId = WS2))),
        mine = Part(emptyList()),
    )
}

abstract class WorkParityBase(private val lang: String, private val dark: Boolean, private val suffix: String) {
    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    private fun shoot(state: String, content: @Composable (vm: WorkViewModel, ui: WorkUi) -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    val app = androidx.compose.ui.platform.LocalContext.current.container
                    // the same keys as WorkShell's: the shell finds these instances
                    val vm = viewModel(key = "work-${WorkFx.WS}") { WorkViewModel(app, WorkFx.WS) }
                    val vm2 = viewModel(key = "work-${WorkFx.WS2}") { WorkViewModel(app, WorkFx.WS2) }
                    LaunchedEffect(Unit) {
                        repeat(14) {
                            vm.preview(WorkFx.ui())
                            vm2.preview(WorkFx.ui2())
                            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { kotlinx.coroutines.delay(250) }
                        }
                    }
                    androidx.compose.runtime.CompositionLocalProvider(LocalWorkHost provides AndroidWorkHost(androidx.compose.ui.platform.LocalContext.current, app)) {
                        Box(Modifier.fillMaxSize().statusBarsPadding()) { content(vm, WorkFx.ui()) }
                    }
                }
            }
        }
        Thread.sleep(3200)
        Parity.shoot(rule, "brain", state + suffix, lang, dark)
    }

    private fun page(state: String, tab: ProjectTab) = shoot(state) { vm, ui ->
        ProjectPage(vm, ui, WorkFx.space, WorkFx.PR, tab, onTab = {}, onTicket = {})
    }

    @Test fun shell() = shoot("work-shell") { _, _ ->
        val app0 = androidx.compose.ui.platform.LocalContext.current.container
        WorkShell(androidx.compose.ui.platform.LocalContext.current.container, listOf(WorkFx.space, WorkFx.space2), Profile("sample", "Dev"), onProfileClick = {}, screens = androidWorkScreens(androidx.compose.ui.platform.LocalContext.current.container),
            viewModelFor = { id -> viewModel(key = "work-$id") { WorkViewModel(app0, id) } }) { _ -> Box(Modifier.size(84.dp)) }
    }
    @Test fun today() = shoot("work-today") { vm, ui -> WorkToday(vm, ui, WorkFx.space, onTicket = {}, onEri = {}, onProject = {}) }
    @Test fun projects() = shoot("work-projects") { vm, ui -> WorkProjects(vm, ui, WorkFx.space, onOpen = {}) }
    @Test fun tickets() = shoot("work-tickets") { vm, ui -> WorkTickets(vm, ui, WorkFx.space, onTicket = {}) }
    @Test fun eri() = shoot("work-eri") { vm, ui -> WorkEri(vm, ui, WorkFx.space) }
    @Test fun more() = shoot("work-more") { vm, ui -> WorkMore(vm, ui, WorkFx.space, androidWorkScreens(androidx.compose.ui.platform.LocalContext.current.container), onSection = {}, onPersonal = {}) }
    @Test fun overview() = page("work-project-overview", ProjectTab.PANORAMICA)
    @Test fun projectTickets() = page("work-project-tickets", ProjectTab.TICKET)
    @Test fun code() = page("work-project-code", ProjectTab.CODICE)
    @Test fun chat() = page("work-project-chat", ProjectTab.CHAT)
    @Test fun members() = page("work-project-members", ProjectTab.MEMBRI)
    @Test fun ticket() = shoot("work-ticket") { vm, ui -> TicketSheet(vm, ui, WorkFx.space, "t1", onDismiss = {}) }
}

@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = ParityBrainApplication::class, qualifiers = "w402dp-h874dp-xxhdpi")
class WorkParityTest(lang: String, dark: Boolean) : WorkParityBase(lang, dark, "") {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }
}

@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = ParityBrainApplication::class, qualifiers = "w402dp-h2200dp-xxhdpi")
class WorkTallParityTest(lang: String, dark: Boolean) : WorkParityBase(lang, dark, "-tall") {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }
}
