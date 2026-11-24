package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.SchedulePatch
import io.github.enricof64.eri.chatui.proposals.ProposalsSource
import io.github.enricof64.eri.chatui.proposals.RepositoryProposalsSource
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.ProposalSummary
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.net.ConversationQuery
import io.github.enricof64.eri.shared.spaces.SpaceRules

/** What the side panel's pages read from the server (a fake in tests and for the iOS screenshots). */
interface PanelBackend {
    /** The person's projects, ONE list (SPEC §290). */
    suspend fun projects(): List<HistoryProject>

    /** The chats of one project, newest first. */
    suspend fun projectChats(projectId: String): List<HistoryConversation>

    /** The agents the person can use (the server returns the ones visible to them). */
    suspend fun agents(): List<ChatAgent>

    /** The person's scheduled / recurring tasks. */
    suspend fun schedules(): List<Schedule>

    /** Pauses or resumes a schedule; returns the stored one. */
    suspend fun setScheduleEnabled(id: String, enabled: Boolean): Schedule

    /** The tool sources (MCP / OpenAPI servers) of the person, for the Studio list. */
    suspend fun sources(): List<McpServer>

    /** The address of the web app of this profile (for «open on the web»), or null. */
    suspend fun webUrl(): String?

    /** SPEC §425: the agents with their live state, or null when the server has the roster off (the page is then as before). */
    suspend fun roster(): List<AgentRosterEntry>? = null

    /** SPEC §425: the id of the agent's home conversation (created and pinned if missing), or null when the server has it off. */
    suspend fun openHome(agentId: String): String? = null

    /** SPEC §423: what waits in the proposals inbox, or null when the server's catalogue does not say the inbox is on (never inferred). */
    suspend fun proposalsSummary(): ProposalSummary? = null

    /** The proposals the inbox page reads and decides; null on a backend without one. */
    val proposals: ProposalsSource? get() = null

    /** The repository behind the calls, for the pages that edit (the Agent Studio); null on a fixture, which keeps the read-only page. */
    val repository: BrainRepository? get() = null
}

/** The real backend: the active profile of [repository]. */
class RepositoryPanelBackend(override val repository: BrainRepository) : PanelBackend {
    /**
     * Same call as Android and the web chat (SPEC §290): with a work space, the folders of every space from
     * `projectsEverywhere`; otherwise the personal list. A server without spaces answers 404: personal.
     */
    override suspend fun projects(): List<HistoryProject> {
        val snap = runCatching { repository.refreshSpaces() }.getOrNull()
        val api = repository.history()
        val all = if (PanelRules.everywhere(snap?.enabled == true, snap?.spaces.orEmpty())) api.projectsEverywhere()
        else api.projects(archived = false, scope = ConversationScope.ALL)
        return PanelRules.projectList(all)
    }

    override suspend fun projectChats(projectId: String): List<HistoryConversation> =
        repository.history().conversations(ConversationQuery(projectId = projectId, limit = 50)).results

    override suspend fun agents(): List<ChatAgent> = repository.agents().list()

    override suspend fun schedules(): List<Schedule> = repository.automation().schedules().schedules

    override suspend fun setScheduleEnabled(id: String, enabled: Boolean): Schedule =
        repository.automation().patchSchedule(id, SchedulePatch(enabled = enabled))

    override suspend fun sources(): List<McpServer> = repository.automation().mcpServers().servers

    override suspend fun webUrl(): String? = repository.profiles.state.value.active?.serverUrl

    override suspend fun roster(): List<AgentRosterEntry>? {
        val api = repository.agents()
        if (!api.catalogue().autonomy.roster) return null        // the flag is the server's, never inferred
        return api.roster().agents
    }

    override suspend fun openHome(agentId: String): String? =
        repository.agents().openHome(agentId).conversationId.ifBlank { null }

    override suspend fun proposalsSummary(): ProposalSummary? {
        val api = repository.agents()
        if (!api.catalogue().autonomy.proposalsInbox) return null   // the flag is the server's, never inferred
        return api.proposalSummary()
    }

    override val proposals: ProposalsSource = RepositoryProposalsSource(repository)
}
