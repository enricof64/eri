// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

/** The five slots of the Lavoro bar: Oggi · Progetti · [ERI orb] · Ticket · Altro. */
enum class WorkTab { OGGI, PROGETTI, ERI, TICKET, ALTRO }

/** The tabs of a project page (mockup «Lavoro»): Panoramica · Ticket · Codice · Architettura · Mappe (SPEC §188.5) · Note · Documenti · Chat · Membri. */
enum class ProjectTab { PANORAMICA, TICKET, CODICE, FILE, ARCHITETTURA, MAPPE, NOTE, DOCUMENTI, CHAT, MEMBRI, WIKI }

/** Where the Lavoro shell is: a tab, an open project (and its tab), an open ticket, a personal section. */
data class WorkState(
    val tab: WorkTab = WorkTab.OGGI,
    val project: String? = null,
    val projectTab: ProjectTab = ProjectTab.PANORAMICA,
    /** A ticket open in the sheet (id or key). */
    val ticket: String? = null,
    /** SPEC §131: the space of the open project / ticket (each names its own); null = not known. */
    val space: String? = null,
    /** A personal section opened from the Lavoro shell (an `AppSection` name): no section disappears. */
    val section: String? = null,
)

/** The navigation rules of the Lavoro shell. Pure, unit-tested. */
object WorkNav {
    /** A tap on a slot: that tab at its root (an open project closes). */
    fun go(st: WorkState, tab: WorkTab): WorkState = WorkState(tab = tab)

    /** [space] = the project's space (null keeps the one already open). */
    fun openProject(st: WorkState, id: String, tab: ProjectTab = ProjectTab.PANORAMICA, space: String? = null): WorkState =
        st.copy(tab = WorkTab.PROGETTI, project = id, projectTab = tab, ticket = null, section = null, space = space ?: st.space)

    fun projectTab(st: WorkState, tab: ProjectTab): WorkState = st.copy(projectTab = tab)

    /** [space] = the ticket's space; null = the open project's. */
    fun openTicket(st: WorkState, ref: String, space: String? = null): WorkState = st.copy(ticket = ref, space = space ?: st.space)

    /** A personal section, inside the Lavoro shell (Back returns where it was opened from). */
    fun openSection(st: WorkState, section: String): WorkState = st.copy(section = section, ticket = null)

    /** System Back: ticket → its list; section → where it was opened; project section → project home; home → Progetti; any tab → Oggi; Oggi → null (leave). */
    fun back(st: WorkState): WorkState? = when {
        st.ticket != null -> st.copy(ticket = null, space = if (st.project != null) st.space else null)
        st.section != null -> st.copy(section = null)
        st.project != null && st.projectTab != ProjectTab.PANORAMICA -> st.copy(projectTab = ProjectTab.PANORAMICA)  // a section → the project home
        st.project != null -> WorkState(tab = WorkTab.PROGETTI)
        st.tab != WorkTab.OGGI -> WorkState(tab = WorkTab.OGGI)
        else -> null
    }

    fun save(st: WorkState): List<String> =
        listOf(st.tab.name, st.project.orEmpty(), st.projectTab.name, st.ticket.orEmpty(), st.space.orEmpty(), st.section.orEmpty())

    fun restore(l: List<String>): WorkState = WorkState(
        tab = WorkTab.entries.firstOrNull { it.name == l.getOrNull(0) } ?: WorkTab.OGGI,
        project = l.getOrNull(1)?.takeIf { it.isNotBlank() },
        projectTab = ProjectTab.entries.firstOrNull { it.name == l.getOrNull(2) } ?: ProjectTab.PANORAMICA,
        ticket = l.getOrNull(3)?.takeIf { it.isNotBlank() },
        space = l.getOrNull(4)?.takeIf { it.isNotBlank() },
        section = l.getOrNull(5)?.takeIf { it.isNotBlank() },
    )
}
