// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.crews.Crew
import io.github.enricof64.eri.shared.crews.CrewRun

/** Crews (brain-assist SPEC §854) as the screens see them: a seam so the view model is tested without a server. */
interface CrewSource {
    suspend fun list(): List<Crew>
    suspend fun run(crewId: String, goal: String): String
    suspend fun runView(job: String): CrewRun
    suspend fun gate(job: String, slot: String, since: Double, approve: Boolean, comment: String)
    suspend fun message(job: String, slot: String, text: String): String
    suspend fun confirmAuto(crewId: String): Crew
}

/** The real one: the crews API of the ACTIVE profile. */
class ApiCrewSource(private val repository: BrainRepository) : CrewSource {
    override suspend fun list() = repository.crews().list()
    override suspend fun run(crewId: String, goal: String) = repository.crews().run(crewId, goal).job
    override suspend fun runView(job: String) = repository.crews().runView(job)
    override suspend fun gate(job: String, slot: String, since: Double, approve: Boolean, comment: String) =
        repository.crews().gate(job, slot, since, approve, comment)
    override suspend fun message(job: String, slot: String, text: String) = repository.crews().message(job, slot, text)
    override suspend fun confirmAuto(crewId: String) = repository.crews().confirmAuto(crewId)
}

/** A host without a repository (a preview): no crews. */
object NoCrewSource : CrewSource {
    override suspend fun list(): List<Crew> = emptyList()
    override suspend fun run(crewId: String, goal: String): String = error("no crews")
    override suspend fun runView(job: String): CrewRun = error("no crews")
    override suspend fun gate(job: String, slot: String, since: Double, approve: Boolean, comment: String) = error("no crews")
    override suspend fun message(job: String, slot: String, text: String): String = error("no crews")
    override suspend fun confirmAuto(crewId: String): Crew = error("no crews")
}
