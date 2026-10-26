package io.github.enricof64.eri.ui.work

import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot

/** Which shell Second Brain draws (SPEC §77): the personal one of today, or Lavoro. */
enum class ShellKind {
    PERSONAL, WORK;

    companion object {
        /** Lavoro only with spaces on and a work space chosen; everything else is today's app. */
        fun of(s: SpaceSnapshot): ShellKind = if (SpaceRules.activeWork(s) != null) WORK else PERSONAL
    }
}

/** The five slots of the Lavoro bar: Oggi · Progetti · [ERI orb] · Ticket · Altro. */
enum class WorkTab { OGGI, PROGETTI, ERI, TICKET, ALTRO }

/** The tabs of a project page (mockup «Lavoro»): Panoramica · Ticket · Codice · Architettura · Note · Documenti · Chat · Membri. */
enum class ProjectTab { PANORAMICA, TICKET, CODICE, ARCHITETTURA, NOTE, DOCUMENTI, CHAT, MEMBRI }

/** Where the Lavoro shell is: a tab, an open project (and its tab), an open ticket. */
data class WorkState(
    val tab: WorkTab = WorkTab.OGGI,
    val project: String? = null,
    val projectTab: ProjectTab = ProjectTab.PANORAMICA,
    /** A ticket open in the sheet (id or key). */
    val ticket: String? = null,
)

/** The navigation rules of the Lavoro shell. Pure, unit-tested. */
object WorkNav {
    /** A tap on a slot: that tab at its root (an open project closes). */
    fun go(st: WorkState, tab: WorkTab): WorkState = WorkState(tab = tab)

    fun openProject(st: WorkState, id: String, tab: ProjectTab = ProjectTab.PANORAMICA): WorkState =
        st.copy(tab = WorkTab.PROGETTI, project = id, projectTab = tab, ticket = null)

    fun projectTab(st: WorkState, tab: ProjectTab): WorkState = st.copy(projectTab = tab)

    fun openTicket(st: WorkState, ref: String): WorkState = st.copy(ticket = ref)

    /** System Back: ticket → its list; project → Progetti; any tab → Oggi; Oggi → null (leave). */
    fun back(st: WorkState): WorkState? = when {
        st.ticket != null -> st.copy(ticket = null)
        st.project != null -> WorkState(tab = WorkTab.PROGETTI)
        st.tab != WorkTab.OGGI -> WorkState(tab = WorkTab.OGGI)
        else -> null
    }

    fun save(st: WorkState): List<String> = listOf(st.tab.name, st.project.orEmpty(), st.projectTab.name, st.ticket.orEmpty())

    fun restore(l: List<String>): WorkState = WorkState(
        tab = WorkTab.entries.firstOrNull { it.name == l.getOrNull(0) } ?: WorkTab.OGGI,
        project = l.getOrNull(1)?.takeIf { it.isNotBlank() },
        projectTab = ProjectTab.entries.firstOrNull { it.name == l.getOrNull(2) } ?: ProjectTab.PANORAMICA,
        ticket = l.getOrNull(3)?.takeIf { it.isNotBlank() },
    )
}
