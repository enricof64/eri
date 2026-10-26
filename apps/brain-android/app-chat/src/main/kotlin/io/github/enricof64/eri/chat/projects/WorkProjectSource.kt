package io.github.enricof64.eri.chat.projects

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.ForkGraph
import io.github.enricof64.eri.shared.work.ArchitectureView
import io.github.enricof64.eri.shared.work.HubProject
import io.github.enricof64.eri.shared.work.ProjectHub
import io.github.enricof64.eri.shared.work.Ticket
import kotlinx.serialization.json.JsonObject

interface WorkProjectSource {
    suspend fun hub(spaceId: String, projectId: String): ProjectHub
    suspend fun tickets(spaceId: String, projectId: String): List<Ticket>
    suspend fun forksGraph(spaceId: String, projectId: String): ForkGraph
    suspend fun architecture(spaceId: String, projectId: String): ArchitectureView
    suspend fun architectureHtml(spaceId: String, projectId: String, dark: Boolean, lang: String): String
    suspend fun merge(spaceId: String, sessionId: String)
    suspend fun setColor(spaceId: String, projectId: String, color: String?): HubProject
}

class ApiWorkProjectSource(private val repository: BrainRepository) : WorkProjectSource {
    override suspend fun hub(spaceId: String, projectId: String): ProjectHub =
        repository.workApi(spaceId).hub(projectId)

    override suspend fun tickets(spaceId: String, projectId: String): List<Ticket> {
        val ticketList = repository.workApi(spaceId).tickets(project = projectId, open = true, limit = 100)
        return ticketList.tickets
    }

    override suspend fun forksGraph(spaceId: String, projectId: String): ForkGraph =
        repository.workApi(spaceId).forksGraph(projectId)

    override suspend fun architecture(spaceId: String, projectId: String): ArchitectureView =
        repository.workApi(spaceId).architecture(projectId)

    override suspend fun architectureHtml(spaceId: String, projectId: String, dark: Boolean, lang: String): String =
        repository.workApi(spaceId).architectureHtml(projectId, dark = dark, lang = lang)

    override suspend fun merge(spaceId: String, sessionId: String) {
        repository.workApi(spaceId).mergeSession(sessionId)
    }

    override suspend fun setColor(spaceId: String, projectId: String, color: String?): HubProject =
        repository.workApi(spaceId).setProjectColor(projectId, color)
}
