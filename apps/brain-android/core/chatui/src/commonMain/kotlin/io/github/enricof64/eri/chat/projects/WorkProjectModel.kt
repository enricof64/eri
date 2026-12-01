// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.projects

import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceRules

enum class WorkTab { CHAT, MAPS, SETTINGS }

object WorkProjectModel {
    val TABS: List<WorkTab> = listOf(WorkTab.CHAT, WorkTab.MAPS, WorkTab.SETTINGS)

    /** The tabs of [p]: «Mappe» (SPEC §185) only for a project of a work space. */
    fun tabsFor(p: HistoryProject): List<WorkTab> =
        if (workRef(p)?.let { SpaceRules.isWorkId(it.first) } == true) TABS else TABS - WorkTab.MAPS

    /**
     * Extract space and project reference from a HistoryProject.
     * Returns (spaceId, brainProjectId) pair, or null if either is missing/blank.
     */
    fun workRef(p: HistoryProject): Pair<String, String>? {
        val spaceId = p.spaceId ?: p.space?.id
        val projectId = p.brainProjectId
        return if (!spaceId.isNullOrBlank() && !projectId.isNullOrBlank()) {
            spaceId to projectId
        } else {
            null
        }
    }

    /**
     * One list of projects (SPEC §130): first = «Progetti» — every folder with a
     * Brain project behind it (`brain_project_id` set, managed or not, of any
     * space, including a personal one) — second = «Cartelle» (the rest, system
     * folders last). Order kept otherwise.
     */
    fun split(projects: List<HistoryProject>): Pair<List<HistoryProject>, List<HistoryProject>> {
        val work = mutableListOf<HistoryProject>()
        val mine = mutableListOf<HistoryProject>()

        for (project in projects) {
            val isWork = project.managed || !project.brainProjectId.isNullOrBlank()
            if (isWork) {
                work.add(project)
            } else {
                mine.add(project)
            }
        }

        // System folders last in mine
        val (nonSystem, system) = mine.partition { !it.system }
        return work to (nonSystem + system)
    }

    /**
     * Work spaces where the person may convert a folder (owner/admin):
     * from a list of `Space` (`isWork && canManage`).
     */
    fun convertTargets(spaces: List<Space>): List<Space> {
        return spaces.filter { it.isWork && it.canManage }
    }

    /**
     * Managed folders to merge into: folders where the person is admin,
     * not archived, in work spaces the person can manage.
     */
    fun mergeTargets(folders: List<HistoryProject>, adminSpaces: List<Space>): List<HistoryProject> {
        val adminSpaceIds = adminSpaces.map { it.id }.toSet()
        return folders.filter { it.managed && !it.archived && !it.brainProjectId.isNullOrBlank() && it.spaceId in adminSpaceIds }.sortedBy { it.name.lowercase() }
    }
}
