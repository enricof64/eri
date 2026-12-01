// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.sections

import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.foundation.layout.padding
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.nav.AltroGrid
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionContent as SharedSectionContent
import io.github.enricof64.eri.brainshell.nav.SectionScreens
import io.github.enricof64.eri.brainshell.spaces.SecondBrainSpaces
import io.github.enricof64.eri.brainshell.spaces.WorkLensToggle
import io.github.enricof64.eri.brainshell.spaces.rememberSpaces
import io.github.enricof64.eri.container

// «Altro» and the map section → screen are `:core:brainshell`'s (`AltroGrid`, `SectionContent`, SPEC 605); what stays here is what
// Android wires: which screens it has and the app-wide unread counter and spaces the grid reads.

/** What Android draws for each section (the screens of ERI, Oggi are the shell's own tabs). */
private val androidScreens = SectionScreens(
    memories = { MemoriesScreen() },
    journal = { JournalScreen() },
    notifications = { NotificationsScreen() },
    calendar = { CalendarScreen() },
    files = { FilesScreen() },
    wiki = { WikiScreen() },
    tasks = { TasksScreen() },
    news = { NewsScreen() },
    contacts = { ContactsScreen() },
    calls = { CallsScreen() },
    map = { MapScreen() },
    finance = { FinanceScreen() },
    health = { HealthScreen() },
    graph = { GraphScreen() },
    system = { SystemScreen() },
    spaces = { io.github.enricof64.eri.ui.spaces.SpacesScreen() },
)

/** Il contenuto di una sezione "nuova" (non OGGI/ERI). */
@Composable
fun SectionContent(section: AppSection, modifier: Modifier = Modifier) = SharedSectionContent(section, androidScreens, modifier)

/**
 * «Altro» (redesign v1): «Il tuo Brain», le sezioni fuori dalla barra in tre gruppi, tessere a due colonne; il filtro in cima resta.
 * [onSettings] = la tessera «Impostazioni» (profili, tema, assistente…), che prima stava solo sotto l'avatar.
 */
@Composable
fun MoreScreen(onPick: (AppSection) -> Unit, onSettings: (() -> Unit)? = null) {
    val app = androidx.compose.ui.platform.LocalContext.current.container
    val unread = io.github.enricof64.eri.inbox.Inbox.unread.collectAsState().value
    val spaces = rememberSpaces(app)
    AltroGrid(
        sections = AppSection.entries.filter { SecondBrainSpaces.offered(it, spaces) }, unread = unread, onPick = onPick, onSettings = onSettings,
        header = { WorkLensToggle(app, Modifier.padding(top = 6.dp)) },
    )
}
