// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.brainshell.MoreSection
import io.github.enricof64.eri.brainshell.nav.AltroGrid
import io.github.enricof64.eri.brainshell.nav.AppSection

/**
 * «Altro» on iOS: the grid of [AltroGrid] (the one Android draws, SPEC 605) over the sections the iOS app has. Task is ERI Task, Map
 * is not ported (News is, SPEC §472: read only); Progetti (SPEC 834) only where the app has it and the person a work space. [unread] is the badge of the Notifiche tile.
 */
@Composable
fun MoreScreen(unread: Int, showProjects: Boolean = false, onPick: (MoreSection) -> Unit) {
    AltroGrid(
        sections = IOS_SECTIONS.keys.filter { it != AppSection.PROGETTI || showProjects }, unread = unread,
        onPick = { s -> IOS_SECTIONS[s]?.let(onPick) },
        onSettings = { onPick(MoreSection.SETTINGS) },
    )
}

/** The sections of «Altro» the iOS app has, and the destination each one opens (Settings is a tile of its own). */
internal val IOS_SECTIONS: Map<AppSection, MoreSection> = mapOf(
    AppSection.PROGETTI to MoreSection.PROJECTS,
    AppSection.NOTIFICHE to MoreSection.NOTIFICATIONS,
    AppSection.SALUTE to MoreSection.HEALTH,
    AppSection.FINANZA to MoreSection.FINANCE,
    AppSection.NEWS to MoreSection.NEWS,
    AppSection.DIARIO to MoreSection.JOURNAL,
    AppSection.CONTATTI to MoreSection.CONTACTS,
    AppSection.WIKI to MoreSection.WIKI,
    AppSection.GRAFO to MoreSection.GRAPH,
    AppSection.CHIAMATE to MoreSection.CALLS,
    AppSection.DOCUMENTI to MoreSection.FILES,
    AppSection.SISTEMA to MoreSection.SYSTEM,
)

/** The [AppSection] a destination of the iOS shell is (Settings is none). */
internal fun MoreSection.appSection(): AppSection? = IOS_SECTIONS.entries.firstOrNull { it.value == this }?.key
