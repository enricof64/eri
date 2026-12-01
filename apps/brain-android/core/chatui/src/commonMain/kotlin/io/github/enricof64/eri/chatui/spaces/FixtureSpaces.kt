// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.spaces

import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.SpaceRef
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceProject

/** A work space with a valid id (`ws_` + 26 Crockford characters), so the real id rules accept it. Everything here is invented. */
const val FIXTURE_WORK_SPACE = "ws_01HZ7ACME0WRKSPCE0000000AA"
const val FIXTURE_WORK_NAME = "Acme"

/** Sample work spaces for the iOS app's `-eriDevFixture` run and for tests: one space «Acme» with two projects. */
class FixtureSpacesBackend(
    /** What [refresh] answers; false = the server cannot be reached (airplane mode). */
    private val reachable: () -> Boolean = { true },
) : ChatSpacesBackend {
    private var active: String? = null
    private val extra = mutableListOf<SpaceProject>()

    /** The spaces entered, in order (tests). */
    val entered = mutableListOf<String?>()

    /** The network calls made (tests): none of them may happen when a space is only switched. */
    val networkCalls = mutableListOf<String>()
    /** Test seam: what `folderFor` throws (a cancelled request, a non-API error). */
    var folderFailure: Throwable? = null

    override fun workSpaces(): List<Space> = listOf(Space(id = FIXTURE_WORK_SPACE, kind = "work", name = FIXTURE_WORK_NAME, role = "member"))
    override fun active(): String? = active
    override suspend fun enter(spaceId: String?) { active = spaceId; entered += spaceId }
    override suspend fun refresh(): Boolean { networkCalls += "refresh"; return reachable() }

    override suspend fun projects(spaceId: String): List<SpaceProject> {
        networkCalls += "projects"
        if (!reachable()) throw io.github.enricof64.eri.shared.net.BrainApiException(0, "network", "offline")
        return FIXTURE_SPACE_PROJECTS + extra
    }

    override suspend fun createProject(spaceId: String, name: String): SpaceProject {
        networkCalls += "createProject"
        if (!reachable()) throw io.github.enricof64.eri.shared.net.BrainApiException(0, "network", "offline")
        return SpaceProject(id = "pr-" + (extra.size + 10), name = name).also { extra += it }
    }

    override suspend fun folderFor(spaceId: String, project: SpaceProject): HistoryProject {
        networkCalls += "folderFor"
        folderFailure?.let { throw it }
        enter(spaceId)
        return HistoryProject(id = "f-" + project.id, name = project.name, brainProjectId = project.id, spaceId = spaceId, space = SpaceRef(spaceId, FIXTURE_WORK_NAME))
    }

    companion object {
        val FIXTURE_SPACE_PROJECTS = listOf(
            SpaceProject(id = "pr-launch", name = "Product launch"),
            SpaceProject(id = "pr-roadmap", name = "Roadmap 2027"),
        )
    }
}
