package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.ScheduleKind
import io.github.enricof64.eri.shared.automation.ScheduleSpec
import io.github.enricof64.eri.chatui.proposals.ProposalsSource
import io.github.enricof64.eri.shared.history.AgentProposal
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.ProposalAgentCount
import io.github.enricof64.eri.shared.history.ProposalSummary
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.RosterPending
import io.github.enricof64.eri.shared.history.RosterUsage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.SpaceRef

/** Sample projects, agents and schedules for the iOS app's `-eriDevFixture` run and for tests; everything here is invented. */
class FixturePanelBackend : PanelBackend {
    private val schedules = FIXTURE_SCHEDULES.toMutableList()

    override suspend fun projects(): List<HistoryProject> = PanelRules.projectList(FIXTURE_PROJECTS)

    override suspend fun projectChats(projectId: String): List<HistoryConversation> =
        listOf(
            HistoryConversation(id = "fx-trip", title = "Weekend in the mountains", preview = "Pack layers.", updatedAt = now() - 7200, projectId = projectId),
            HistoryConversation(id = "fx-bills", title = "Utilities this month", preview = "Electricity is slightly up.", updatedAt = now() - 100_000, projectId = projectId),
        )

    override suspend fun agents(): List<ChatAgent> = FIXTURE_AGENTS

    override suspend fun schedules(): List<Schedule> = schedules.toList()

    override suspend fun setScheduleEnabled(id: String, enabled: Boolean): Schedule {
        val i = schedules.indexOfFirst { it.id == id }
        val n = schedules[i].copy(enabled = enabled)
        schedules[i] = n
        return n
    }

    override suspend fun sources(): List<McpServer> = listOf(
        McpServer(id = "s1", slug = "calendar", name = "Calendar", url = "https://calendar.example", toolsCount = 8),
        McpServer(id = "s2", slug = "notes", name = "Notes", url = "https://notes.example", toolsCount = 5, enabled = false),
    )

    override suspend fun webUrl(): String? = "https://eri.example"

    override suspend fun roster(): List<AgentRosterEntry>? = listOf(
        AgentRosterEntry(id = "a-chef", name = "Chef", emoji = "\uD83C\uDF73", state = "working", detail = "Weekly menu", autonomy = "propose",
            homeConversation = "fx-trip", usage = RosterUsage(runsToday = 3, capRuns = 6)),
        AgentRosterEntry(id = "a-coach", name = "Writing coach", state = "waiting_for_you", autonomy = "propose", pending = RosterPending(proposals = 2)),
    )

    override suspend fun openHome(agentId: String): String? = "fx-trip"

    private val fixtureProposals = listOf(
        AgentProposal(id = "fx-p1", agentId = "a-coach", agentName = "Writing coach", label = "Notes: create «Draft outline»", tool = "create_note",
            params = JsonObject(mapOf("title" to JsonPrimitive("Draft outline"), "text" to JsonPrimitive("Three sections, one example each."))), created = now() - 5400, ageSeconds = 5400),
        AgentProposal(id = "fx-p2", agentId = "a-coach", agentName = "Writing coach", label = "Tasks: add «Send the draft»", tool = "create_task",
            params = JsonObject(mapOf("title" to JsonPrimitive("Send the draft"))), created = now() - 900, ageSeconds = 900),
    )

    override suspend fun proposalsSummary(): ProposalSummary? = ProposalSummary(pending = 2,
        byAgent = listOf(ProposalAgentCount(agentId = "a-coach", name = "Writing coach", pending = 2)))

    override val proposals: ProposalsSource = object : ProposalsSource {
        override suspend fun pending(): List<AgentProposal> = fixtureProposals
        override suspend fun decide(id: String, approve: Boolean): AgentProposal =
            fixtureProposals.first { it.id == id }.copy(status = if (approve) "executed" else "rejected")
    }

    companion object {
        private fun now(): Double = kotlin.time.Clock.System.now().epochSeconds.toDouble()

        val FIXTURE_PROJECTS = listOf(
            HistoryProject(id = "p-home", name = "Home renovation", description = "Quotes, plans and the bathroom checklist.", color = "#c0763a",
                conversationCount = 4, defaultAgentId = "a-chef",
                knowledgeFolders = listOf(KnowledgeFolder(path = "/Home/Renovation"), KnowledgeFolder(path = "/Home/Quotes"))),
            HistoryProject(id = "p-launch", name = "Product launch", description = "Plan, copy and the launch checklist.", color = "#3a7fc0",
                conversationCount = 12, spaceId = io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_SPACE, space = SpaceRef(io.github.enricof64.eri.chatui.spaces.FIXTURE_WORK_SPACE, "Acme"), brainProjectId = "pr-launch"),
            HistoryProject(id = "p-trip", name = "Trip to Japan", color = "#4aa066", conversationCount = 2),
        )

        val FIXTURE_AGENTS = listOf(
            ChatAgent(id = "a-chef", name = "Chef", emoji = "\uD83C\uDF73", color = "#c0763a", description = "Recipes, menus and shopping lists from what is in the fridge.",
                starters = listOf("Plan this week's dinners", "What can I cook with eggs and spinach?"), lastUsedAt = 1.0, lastConversationId = "fx-trip"),
            ChatAgent(id = "a-coach", name = "Writing coach", emoji = "\u270D\uFE0F", color = "#3a7fc0", description = "Tightens drafts and explains why."),
            ChatAgent(id = "a-legal", name = "Contract reader", description = "Published by your team: reads contracts and flags unusual clauses.",
                shared = true, editable = false, owner = "team"),
        )

        val FIXTURE_SCHEDULES = listOf(
            Schedule(id = "sc1", name = "Morning brief", prompt = "Summarise my day", schedule = ScheduleSpec(kind = ScheduleKind.DAILY, time = "07:30"),
                nextRunLocal = "Tomorrow 07:30", lastStatus = "ok", conversationId = "fx-trip"),
            Schedule(id = "sc2", name = "Weekly review", prompt = "What did I do this week?",
                schedule = ScheduleSpec(kind = ScheduleKind.WEEKLY, time = "18:00", days = listOf("fri")), nextRunLocal = "Friday 18:00", lastStatus = "failed"),
            Schedule(id = "sc3", name = "Bills check", prompt = "Any new bills?", schedule = ScheduleSpec(kind = ScheduleKind.HOURLY, everyHours = 6, minute = 0), enabled = false),
        )
    }
}
