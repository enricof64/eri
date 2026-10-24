package io.github.enricof64.eri.ui

import io.github.enricof64.eri.ui.sections.AppSection

/** The five slots of the nav bar (redesign v1): Oggi · Agenda · [ERI orb] · Memorie · Altro. */
enum class ShellTab { OGGI, AGENDA, ERI, MEMORIE, ALTRO }

/**
 * Where the shell is: a [tab], optionally a sub-section of «Altro» ([sub]),
 * and the tab the sub-section was opened [from] (Back returns there: Oggi's
 * cards, Altro's grid, or the tab a deep link interrupted).
 */
data class ShellState(
    val tab: ShellTab = ShellTab.OGGI,
    val sub: AppSection? = null,
    val from: ShellTab = ShellTab.ALTRO,
) {
    /** The section on screen (OGGI, ERI, CALENDARIO, MEMORIE or the sub-section); null = the «Altro» grid. */
    val section: AppSection?
        get() = sub ?: when (tab) {
            ShellTab.OGGI -> AppSection.OGGI
            ShellTab.AGENDA -> AppSection.CALENDARIO
            ShellTab.ERI -> AppSection.ERI
            ShellTab.MEMORIE -> AppSection.MEMORIE
            ShellTab.ALTRO -> null
        }
}

/** The navigation rules of the shell (README «State»: tab, sub, from). Pure, unit-tested. */
object ShellNav {
    /** The tab that shows [s] directly, or null for a sub-section of «Altro». */
    fun tabOf(s: AppSection): ShellTab? = when (s) {
        AppSection.OGGI -> ShellTab.OGGI
        AppSection.ERI -> ShellTab.ERI
        AppSection.CALENDARIO -> ShellTab.AGENDA
        AppSection.MEMORIE -> ShellTab.MEMORIE
        else -> null
    }

    /** A tap on a nav slot: that tab, at its root. */
    fun go(st: ShellState, tab: ShellTab): ShellState = ShellState(tab = tab, from = st.from)

    /** Opens [s] from wherever we are: a tab, or a sub-section that remembers where we came from. */
    fun open(st: ShellState, s: AppSection): ShellState {
        tabOf(s)?.let { return go(st, it) }
        val from = if (st.sub != null) st.from else st.tab
        return ShellState(tab = ShellTab.ALTRO, sub = s, from = from)
    }

    /** System Back: sub-section → where it came from; any tab → Oggi; Oggi → null (leave the app). */
    fun back(st: ShellState): ShellState? = when {
        st.sub != null -> ShellState(tab = st.from, from = st.from)
        st.tab != ShellTab.OGGI -> ShellState(tab = ShellTab.OGGI, from = st.from)
        else -> null
    }

    /** The legacy deep-link tabs: 0 = Oggi, 1 = ERI. */
    fun fromTabRequest(st: ShellState, tab: Int): ShellState = go(st, if (tab == 1) ShellTab.ERI else ShellTab.OGGI)

    /** Saved as three names (rememberSaveable). */
    fun save(st: ShellState): List<String> = listOf(st.tab.name, st.sub?.name.orEmpty(), st.from.name)

    fun restore(l: List<String>): ShellState = ShellState(
        tab = ShellTab.entries.firstOrNull { it.name == l.getOrNull(0) } ?: ShellTab.OGGI,
        sub = AppSection.entries.firstOrNull { it.name == l.getOrNull(1) && tabOf(it) == null },
        from = ShellTab.entries.firstOrNull { it.name == l.getOrNull(2) } ?: ShellTab.ALTRO,
    )

    /** Long-press of the nav orb before it counts as «talk to ERI» (ms). */
    const val LONG_PRESS_MS = 450L
}
