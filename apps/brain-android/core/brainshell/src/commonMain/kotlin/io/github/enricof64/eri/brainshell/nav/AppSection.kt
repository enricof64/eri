// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.nav

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.rounded.AccountBalanceWallet
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Group
import androidx.compose.material.icons.rounded.Hub
import androidx.compose.material.icons.rounded.Map
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material.icons.rounded.Workspaces
import androidx.compose.ui.graphics.vector.ImageVector
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import org.jetbrains.compose.resources.StringResource

/**
 * Gruppi della griglia «Altro» (redesign v1: OGGI / CONOSCENZA / SISTEMA).
 * Le sezioni che il design non prevede (Task, Diario, Chiamate, Mappa,
 * Documenti) stanno nel gruppo più vicino: niente si perde.
 */
enum class SectionGroup(val label: StringResource) {
    OGGI(Res.string.group_today),
    CONOSCENZA(Res.string.group_knowledge),
    SISTEMA(Res.string.group_system),
}

/**
 * Le sezioni dell'app. `OGGI` ed `ERI` restano quelle di prima (HomeScreen
 * le disegna come sempre); le altre sono in questo pacchetto.
 * `inBar` = nella barra in basso del telefono e nel rail (le primarie); le
 * altre stanno sotto "Altro", raggruppate per [SectionGroup].
 * L'ordine conta: 0 = Oggi, 1 = ERI (deep link e notifiche).
 */
enum class AppSection(
    val label: StringResource,
    val icon: ImageVector,
    val inBar: Boolean,
    val blurb: StringResource,
    val group: SectionGroup,
) {
    OGGI(Res.string.section_oggi, Icons.Rounded.WbSunny, true, Res.string.section_oggi_blurb, SectionGroup.OGGI),
    ERI(Res.string.section_eri, Icons.Rounded.AutoAwesome, true, Res.string.section_eri_blurb, SectionGroup.OGGI),
    CALENDARIO(Res.string.section_calendar, Icons.Rounded.CalendarMonth, true, Res.string.section_calendar_blurb, SectionGroup.OGGI),
    MEMORIE(Res.string.section_memories, Icons.Rounded.Psychology, true, Res.string.section_memories_blurb, SectionGroup.CONOSCENZA),
    DIARIO(Res.string.section_journal, Icons.Rounded.AutoStories, false, Res.string.section_journal_blurb, SectionGroup.OGGI),
    TASK(Res.string.section_task, Icons.Rounded.TaskAlt, false, Res.string.section_task_blurb, SectionGroup.OGGI),
    NEWS(Res.string.section_news, Icons.Rounded.Description, false, Res.string.section_news_blurb, SectionGroup.OGGI),
    NOTIFICHE(Res.string.section_notifications, Icons.Rounded.Notifications, false, Res.string.section_notifications_blurb, SectionGroup.OGGI),
    CONTATTI(Res.string.section_contacts, Icons.Rounded.Group, false, Res.string.section_contacts_blurb, SectionGroup.CONOSCENZA),
    CHIAMATE(Res.string.section_calls, Icons.Rounded.Call, false, Res.string.section_calls_blurb, SectionGroup.CONOSCENZA),
    MAPPA(Res.string.section_map, Icons.Rounded.Map, false, Res.string.section_map_blurb, SectionGroup.CONOSCENZA),
    FINANZA(Res.string.section_finance, Icons.Rounded.AccountBalanceWallet, false, Res.string.section_finance_blurb, SectionGroup.OGGI),
    SALUTE(Res.string.section_health, Icons.Rounded.Favorite, false, Res.string.section_health_blurb, SectionGroup.OGGI),
    DOCUMENTI(Res.string.section_documents, Icons.Rounded.Description, false, Res.string.section_documents_blurb, SectionGroup.CONOSCENZA),
    WIKI(Res.string.section_wiki, Icons.AutoMirrored.Rounded.MenuBook, false, Res.string.section_wiki_blurb, SectionGroup.CONOSCENZA),
    GRAFO(Res.string.section_graph, Icons.Rounded.Hub, false, Res.string.section_graph_blurb, SectionGroup.CONOSCENZA),
    SISTEMA(Res.string.section_system, Icons.Rounded.Memory, false, Res.string.section_system_blurb, SectionGroup.SISTEMA),
    /** SPEC 834: projects, tickets and their administration (it was the body of the «Lavoro» shell); shown only with a work space. */
    PROGETTI(Res.string.section_projects, Icons.Rounded.FolderOpen, false, Res.string.section_projects_blurb, SectionGroup.OGGI),
    /** SPEC §56: Personale e spazi di lavoro; shown only when the server has spaces on. */
    SPAZI(Res.string.section_spaces, Icons.Rounded.Workspaces, false, Res.string.section_spaces_blurb, SectionGroup.SISTEMA),
}

/** Order of the «Altro» tiles: the design's first (Notifiche, Salute, Finanza…), then ours. */
val ALTRO_ORDER = listOf(
    AppSection.NOTIFICHE, AppSection.PROGETTI, AppSection.SALUTE, AppSection.FINANZA, AppSection.TASK, AppSection.DIARIO, AppSection.NEWS,
    AppSection.CONTATTI, AppSection.GRAFO, AppSection.WIKI, AppSection.CHIAMATE, AppSection.DOCUMENTI, AppSection.MAPPA,
    AppSection.SPAZI, AppSection.SISTEMA,
)
