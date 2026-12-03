// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.nav

import androidx.compose.foundation.layout.Box
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.ui.Modifier

/**
 * What the platform draws for each section of [AppSection] (SPEC 605): every screen is a lambda because its controller comes from
 * the platform (Android: a view model per screen; iOS: the loaders of the profile). null = the platform does not have that
 * section; nothing is drawn. Oggi and ERI are the shell's own tabs and are not here.
 */
class SectionScreens(
    val memories: (@Composable () -> Unit)? = null,
    val journal: (@Composable () -> Unit)? = null,
    val notifications: (@Composable () -> Unit)? = null,
    val calendar: (@Composable () -> Unit)? = null,
    val files: (@Composable () -> Unit)? = null,
    val wiki: (@Composable () -> Unit)? = null,
    val tasks: (@Composable () -> Unit)? = null,
    val news: (@Composable () -> Unit)? = null,
    val contacts: (@Composable () -> Unit)? = null,
    val calls: (@Composable () -> Unit)? = null,
    val map: (@Composable () -> Unit)? = null,
    val finance: (@Composable () -> Unit)? = null,
    val health: (@Composable () -> Unit)? = null,
    val graph: (@Composable () -> Unit)? = null,
    val system: (@Composable () -> Unit)? = null,
    val spaces: (@Composable () -> Unit)? = null,
    val projects: (@Composable () -> Unit)? = null,
) {
    /** The screen of [section], or null: the one `when` over [AppSection], so a new section cannot be forgotten by one platform. */
    fun of(section: AppSection): (@Composable () -> Unit)? = when (section) {
        AppSection.MEMORIE -> memories
        AppSection.DIARIO -> journal
        AppSection.NOTIFICHE -> notifications
        AppSection.CALENDARIO -> calendar
        AppSection.DOCUMENTI -> files
        AppSection.WIKI -> wiki
        AppSection.TASK -> tasks
        AppSection.NEWS -> news
        AppSection.CONTATTI -> contacts
        AppSection.CHIAMATE -> calls
        AppSection.MAPPA -> map
        AppSection.FINANZA -> finance
        AppSection.SALUTE -> health
        AppSection.GRAFO -> graph
        AppSection.SISTEMA -> system
        AppSection.SPAZI -> spaces
        AppSection.PROGETTI -> projects
        AppSection.OGGI, AppSection.ERI -> null
    }
}

/** The content of a section drawn full size (the `section` slot of [ShellSlots]): [screens] says what, [modifier] where. */
@Composable
fun SectionContent(section: AppSection, screens: SectionScreens, modifier: Modifier = Modifier) {
    // key: two sections at the same call site must not share remembered state
    Box(modifier) { key(section) { screens.of(section)?.invoke() } }
}
