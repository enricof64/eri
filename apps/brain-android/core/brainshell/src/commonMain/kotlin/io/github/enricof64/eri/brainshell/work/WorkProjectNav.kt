// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.shared.history.ProjectCapabilities

/** What the platform can draw (the host's web views and wiki); the project's own links come from [ProjectCapabilities]. */
data class PlatformSections(val files: Boolean = true, val architecture: Boolean = true, val maps: Boolean = true, val wiki: Boolean = true)

/** Pure rules of the project navigation (home + sections). No UI, unit-tested. */
object ProjectSections {
    /** The sections of a project, in order: those its links and the platform offer. Panoramica is the home, not a section. */
    fun visible(caps: ProjectCapabilities?, platform: PlatformSections): List<ProjectTab> =
        ProjectTab.entries.filter {
            it != ProjectTab.PANORAMICA && it.offered(caps) && when (it) {
                ProjectTab.FILE -> platform.files
                ProjectTab.ARCHITETTURA -> platform.architecture
                ProjectTab.MAPPE -> platform.maps
                ProjectTab.WIKI -> platform.wiki
                else -> true
            }
        }

    /** A saved or requested tab that this project does not offer falls back to the home. */
    fun shown(tab: ProjectTab, caps: ProjectCapabilities?, platform: PlatformSections): ProjectTab =
        if (tab == ProjectTab.PANORAMICA || tab in visible(caps, platform)) tab else ProjectTab.PANORAMICA

    /**
     * The identity of the animated slot of the Lavoro shell. A section switch inside a project must NOT change it: when the key
     * included the project tab, every tap on a section re-created the page (and its header with its scroll position).
     */
    fun contentKey(st: WorkState): WorkState = st.copy(ticket = null, projectTab = ProjectTab.PANORAMICA)
}
