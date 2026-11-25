package io.github.enricof64.eri.ui.sections

import androidx.annotation.StringRes
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.rounded.AccountBalanceWallet
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.GridView
import androidx.compose.material.icons.rounded.Hub
import androidx.compose.material.icons.rounded.Map
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Group
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material.icons.rounded.Workspaces
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.foundation.layout.Box
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.BrainTile
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import androidx.compose.material.icons.rounded.Settings
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * Gruppi della griglia «Altro» (redesign v1: OGGI / CONOSCENZA / SISTEMA).
 * Le sezioni che il design non prevede (Task, Diario, Chiamate, Mappa,
 * Documenti) stanno nel gruppo più vicino: niente si perde.
 */
enum class SectionGroup(@StringRes val label: Int) {
    OGGI(R.string.group_today),
    CONOSCENZA(R.string.group_knowledge),
    SISTEMA(R.string.group_system),
}

/**
 * Le sezioni dell'app. `OGGI` ed `ERI` restano quelle di prima (HomeScreen
 * le disegna come sempre); le altre sono in questo pacchetto.
 * `inBar` = nella barra in basso del telefono e nel rail (le primarie); le
 * altre stanno sotto "Altro", raggruppate per [SectionGroup].
 * L'ordine conta: 0 = Oggi, 1 = ERI (deep link e notifiche).
 */
enum class AppSection(
    @StringRes val label: Int,
    val icon: ImageVector,
    val inBar: Boolean,
    @StringRes val blurb: Int,
    val group: SectionGroup,
) {
    OGGI(R.string.section_oggi, Icons.Rounded.WbSunny, true, R.string.section_oggi_blurb, SectionGroup.OGGI),
    ERI(R.string.section_eri, Icons.Rounded.AutoAwesome, true, R.string.section_eri_blurb, SectionGroup.OGGI),
    CALENDARIO(R.string.section_calendar, Icons.Rounded.CalendarMonth, true, R.string.section_calendar_blurb, SectionGroup.OGGI),
    MEMORIE(R.string.section_memories, Icons.Rounded.Psychology, true, R.string.section_memories_blurb, SectionGroup.CONOSCENZA),
    DIARIO(R.string.section_journal, Icons.Rounded.AutoStories, false, R.string.section_journal_blurb, SectionGroup.OGGI),
    TASK(R.string.section_task, Icons.Rounded.TaskAlt, false, R.string.section_task_blurb, SectionGroup.OGGI),
    NEWS(R.string.section_news, Icons.Rounded.Description, false, R.string.section_news_blurb, SectionGroup.OGGI),
    NOTIFICHE(R.string.section_notifications, Icons.Rounded.Notifications, false, R.string.section_notifications_blurb, SectionGroup.OGGI),
    CONTATTI(R.string.section_contacts, Icons.Rounded.Group, false, R.string.section_contacts_blurb, SectionGroup.CONOSCENZA),
    CHIAMATE(R.string.section_calls, Icons.Rounded.Call, false, R.string.section_calls_blurb, SectionGroup.CONOSCENZA),
    MAPPA(R.string.section_map, Icons.Rounded.Map, false, R.string.section_map_blurb, SectionGroup.CONOSCENZA),
    FINANZA(R.string.section_finance, Icons.Rounded.AccountBalanceWallet, false, R.string.section_finance_blurb, SectionGroup.OGGI),
    SALUTE(R.string.section_health, Icons.Rounded.Favorite, false, R.string.section_health_blurb, SectionGroup.OGGI),
    DOCUMENTI(R.string.section_documents, Icons.Rounded.Description, false, R.string.section_documents_blurb, SectionGroup.CONOSCENZA),
    WIKI(R.string.section_wiki, Icons.AutoMirrored.Rounded.MenuBook, false, R.string.section_wiki_blurb, SectionGroup.CONOSCENZA),
    GRAFO(R.string.section_graph, Icons.Rounded.Hub, false, R.string.section_graph_blurb, SectionGroup.CONOSCENZA),
    SISTEMA(R.string.section_system, Icons.Rounded.Memory, false, R.string.section_system_blurb, SectionGroup.SISTEMA),
    /** SPEC §56: Personale e spazi di lavoro; shown only when the server has spaces on. */
    SPAZI(R.string.section_spaces, Icons.Rounded.Workspaces, false, R.string.section_spaces_blurb, SectionGroup.SISTEMA),
}

/** Voce "Altro" della barra in basso (non è una sezione). */
val MoreIcon: ImageVector = Icons.Rounded.GridView

/** Il contenuto di una sezione "nuova" (non OGGI/ERI). */
@Composable
fun SectionContent(section: AppSection, modifier: Modifier = Modifier) {
    Box(modifier) {
        when (section) {
            AppSection.MEMORIE -> MemoriesScreen()
            AppSection.DIARIO -> JournalScreen()
            AppSection.NOTIFICHE -> NotificationsScreen()
            AppSection.CALENDARIO -> CalendarScreen()
            AppSection.DOCUMENTI -> FilesScreen()
            AppSection.WIKI -> WikiScreen()
            AppSection.TASK -> TasksScreen()
            AppSection.NEWS -> NewsScreen()
            AppSection.CONTATTI -> ContactsScreen()
            AppSection.CHIAMATE -> CallsScreen()
            AppSection.MAPPA -> MapScreen()
            AppSection.FINANZA -> FinanceScreen()
            AppSection.SALUTE -> HealthScreen()
            AppSection.GRAFO -> GraphScreen()
            AppSection.SISTEMA -> SystemScreen()
            AppSection.SPAZI -> io.github.enricof64.eri.ui.spaces.SpacesScreen()
            AppSection.OGGI, AppSection.ERI -> Unit
        }
    }
}

/** Order of the «Altro» tiles: the design's first (Notifiche, Salute, Finanza…), then ours. */
val ALTRO_ORDER = listOf(
    AppSection.NOTIFICHE, AppSection.SALUTE, AppSection.FINANZA, AppSection.TASK, AppSection.DIARIO, AppSection.NEWS,
    AppSection.CONTATTI, AppSection.GRAFO, AppSection.WIKI, AppSection.CHIAMATE, AppSection.DOCUMENTI, AppSection.MAPPA,
    AppSection.SPAZI, AppSection.SISTEMA,
)

/**
 * «Altro» (redesign v1): «Il tuo Brain», le sezioni fuori dalla barra in tre
 * gruppi, tessere a due colonne; il filtro in cima resta (con 13 tessere si fa
 * prima a scrivere «fin»). [onSettings] = la tessera «Impostazioni» (profili,
 * tema, assistente…), che prima stava solo sotto l'avatar.
 */
@Composable
fun MoreScreen(onPick: (AppSection) -> Unit, onSettings: (() -> Unit)? = null) {
    var q by rememberSaveable { mutableStateOf("") }
    val ql = q.trim().lowercase()
    val unread = io.github.enricof64.eri.inbox.Inbox.unread.collectAsState().value
    val spaces = io.github.enricof64.eri.ui.spaces.rememberSpaces()
    val res = androidx.compose.ui.platform.LocalResources.current
    val settingsKeywords = stringResource(Res.string.more_settings_keywords)
    val shown = AppSection.entries.filter { !it.inBar && io.github.enricof64.eri.ui.spaces.SecondBrainSpaces.offered(it, spaces) }
        .filter { ql.isEmpty() || ql in res.getString(it.label).lowercase() || ql in res.getString(it.blurb).lowercase() }
    val settingsShown = onSettings != null && (ql.isEmpty() || ql in settingsKeywords.lowercase())
    LazyVerticalGrid(
        GridCells.Adaptive(156.dp),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = Space.xxl),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(span = { GridItemSpan(maxLineSpan) }, key = "head") {
            Column(Modifier.padding(start = 4.dp, top = 22.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(Res.string.more_title), style = BrainType.screenTitle, color = BrainTheme.colors.t1)
                Text(stringResource(Res.string.more_subtitle), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                io.github.enricof64.eri.ui.spaces.WorkLensToggle(Modifier.padding(top = 6.dp))
                Spacer(Modifier.height(10.dp))
                BrainSearchField(q, { q = it }, stringResource(Res.string.more_search))
            }
        }
        SectionGroup.entries.forEach { g ->
            val inGroup = shown.filter { it.group == g }.sortedBy { ALTRO_ORDER.indexOf(it) }
            val withSettings = g == SectionGroup.SISTEMA && settingsShown
            if (inGroup.isEmpty() && !withSettings) return@forEach
            item(span = { GridItemSpan(maxLineSpan) }, key = "g" + g.name) {
                Overline(stringResource(g.label), Modifier.padding(start = 4.dp, top = 12.dp))
            }
            items(inGroup, key = { it.name }) { s ->
                BrainTile(stringResource(s.label), stringResource(s.blurb), s.icon, onClick = { onPick(s) }, badge = if (s == AppSection.NOTIFICHE) unread else 0)
            }
            if (withSettings) item(key = "settings") {
                BrainTile(stringResource(Res.string.more_settings), stringResource(Res.string.more_settings_blurb), Icons.Rounded.Settings, onClick = { onSettings?.invoke() })
            }
        }
    }
}

/**
 * Icona di una sezione; per «Notifiche» con il numero di non lette (badge).
 * Usata da rail, griglia «Altro» e barra in basso.
 */
@Composable
fun SectionIcon(section: AppSection, tint: Color = androidx.compose.ui.graphics.Color.Unspecified) {
    val unread = if (section == AppSection.NOTIFICHE) io.github.enricof64.eri.inbox.Inbox.unread.collectAsState().value else 0
    UnreadBadge(unread) {
        if (tint == androidx.compose.ui.graphics.Color.Unspecified) Icon(section.icon, null) else Icon(section.icon, null, tint = tint)
    }
}

/** Badge numerico (99+) sopra un'icona; niente badge a zero. */
@Composable
fun UnreadBadge(count: Int, icon: @Composable () -> Unit) {
    if (count <= 0) { icon(); return }
    BadgedBox(badge = { Badge { Text(if (count > 99) "99+" else count.toString()) } }) { icon() }
}
