// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.chat.data.AgentSource
import io.github.enricof64.eri.chat.data.ApiAgentSource
import io.github.enricof64.eri.chat.studio.ApiStudioSource
import io.github.enricof64.eri.chat.studio.StudioSource
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.chat.automation.ApiAutomationSource
import io.github.enricof64.eri.chat.automation.AutomationSource
import io.github.enricof64.eri.chatui.proposals.ProposalsSource
import io.github.enricof64.eri.chatui.proposals.RepositoryProposalsSource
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

    /** The automation API (scheduled tasks, SPEC 615): what Android's `SchedulesViewModel` reads and writes; null on a backend without one. */
    val automation: AutomationSource? get() = null

    /** The tool sources (MCP / OpenAPI servers) of the person, for the Studio list. */
    suspend fun sources(): List<McpServer>

    /** The address of the web app of this profile (for «open on the web»), or null. */
    suspend fun webUrl(): String?

    /** The proposals the inbox page reads and decides; null on a backend without one. */
    val proposals: ProposalsSource? get() = null

    /** The repository behind the calls, for the pages that edit (the Agent Studio); null on a fixture, which keeps the read-only page. */
    val repository: BrainRepository? get() = null

    /** The agents API behind the shared gallery and Studio (SPEC 635): the server's, or a fixture's; null = the read-only pages. */
    val agentSource: AgentSource? get() = repository?.let { ApiAgentSource(it) }

    /** The Studio's API (templates, presets, versions, import / export); null = no Studio. */
    val studioSource: StudioSource? get() = repository?.let { r -> ApiStudioSource(r) { r.sections() } }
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

    override val automation: AutomationSource = ApiAutomationSource(repository)

    override suspend fun sources(): List<McpServer> = repository.automation().mcpServers().servers

    override suspend fun webUrl(): String? = repository.profiles.state.value.active?.serverUrl

    override val proposals: ProposalsSource = RepositoryProposalsSource(repository)

    // One instance for the life of the backend. The interface default builds a NEW source on every read, and the
    // pages key `remember(source)` on it: a fresh key per recomposition rebuilt the view models (and their refresh)
    // in a loop, so the Agents page flickered and never settled. Both sources resolve the active profile per call.
    override val agentSource: AgentSource = ApiAgentSource(repository)
    override val studioSource: StudioSource = ApiStudioSource(repository) { repository.sections() }
}
