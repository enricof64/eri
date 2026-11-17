package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.Schedule
import io.github.enricof64.eri.shared.automation.SchedulePatch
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
}

/** The real backend: the active profile of [repository]. */
class RepositoryPanelBackend(private val repository: BrainRepository) : PanelBackend {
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
}
