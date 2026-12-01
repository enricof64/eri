// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.spaces

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.ProjectCreate
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceProject
import io.github.enricof64.eri.shared.spaces.SpaceRules

/**
 * What ERI Chat needs of work spaces (SPEC §404): the person's work spaces, the space the next request acts in, and the
 * projects of a space. [enter] and [workSpaces] never touch the network, so switching to the space of a chat shown from the
 * offline copy asks nothing of the server; [refresh], [projects], [createProject] and [folderFor] do.
 */
interface ChatSpacesBackend {
    /** The person's work spaces as last stored on the device (empty with spaces off). No network. */
    fun workSpaces(): List<Space>

    /** The space requests act in right now; null = personal. No network. */
    fun active(): String?

    /** Acts in [spaceId] from now on (null = personal). A space the device does not know yet is asked for once. */
    suspend fun enter(spaceId: String?)

    /** Asks the server for the person's spaces and stores them; false = it could not be asked (nothing changes). */
    suspend fun refresh(): Boolean

    /** The projects of a work space (`GET /v1/app/spaces/{id}/projects`). */
    suspend fun projects(spaceId: String): List<SpaceProject>

    /** A new project of a work space (`POST /v1/app/spaces/{id}/projects`, a name only). */
    suspend fun createProject(spaceId: String, name: String): SpaceProject

    /** Whether work space [spaceId] has members other than the person (null = could not be known): decides if a move into it is confirmed. */
    suspend fun otherMembers(spaceId: String): Boolean? = null

    /** The chat folder of [project] in [spaceId], created on first use (every work chat lives in a project, SPEC §54.2). */
    suspend fun folderFor(spaceId: String, project: SpaceProject): HistoryProject
}

/** The real one: the active profile of [repository], which must have a space store. */
class RepositorySpacesBackend(private val repository: BrainRepository) : ChatSpacesBackend {
    private val store get() = repository.spaces ?: error("this app has no space store")
    private val profileId get() = repository.profiles.state.value.active?.id

    override fun workSpaces(): List<Space> = profileId?.let { SpaceRules.workSpaces(store.snapshot(it)) }.orEmpty()

    override fun active(): String? = profileId?.let { store.activeWork(it)?.id }

    override suspend fun enter(spaceId: String?) {
        val id = profileId ?: return
        val target = spaceId?.takeIf(SpaceRules::isWorkId)
        if (target != null && workSpaces().none { it.id == target }) repository.refreshSpaces()
        store.select(id, target)
    }

    override suspend fun refresh(): Boolean = runCatching { repository.refreshSpaces() }.isSuccess

    override suspend fun projects(spaceId: String): List<SpaceProject> = repository.spacesApi().projects(spaceId)

    override suspend fun createProject(spaceId: String, name: String): SpaceProject = repository.spacesApi().createProject(spaceId, name)

    override suspend fun otherMembers(spaceId: String): Boolean? =
        runCatching { repository.spacesApi().members(spaceId).members.size > 1 }.getOrNull()

    override suspend fun folderFor(spaceId: String, project: SpaceProject): HistoryProject {
        enter(spaceId)
        val history = repository.history()
        return history.projects(archived = null).firstOrNull { it.brainProjectId == project.id }
            ?: history.createProject(ProjectCreate(name = project.name.ifBlank { project.id }, brainProjectId = project.id))
    }
}
