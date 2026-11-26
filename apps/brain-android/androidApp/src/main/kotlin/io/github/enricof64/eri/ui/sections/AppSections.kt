package io.github.enricof64.eri.ui.sections

import androidx.annotation.StringRes
import io.github.enricof64.eri.container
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
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionGroup
import io.github.enricof64.eri.brainshell.nav.ALTRO_ORDER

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

/**
 * «Altro» (redesign v1): «Il tuo Brain», le sezioni fuori dalla barra in tre
 * gruppi, tessere a due colonne; il filtro in cima resta (con 13 tessere si fa
 * prima a scrivere «fin»). [onSettings] = la tessera «Impostazioni» (profili,
 * tema, assistente…), che prima stava solo sotto l'avatar.
 */
@Composable
fun MoreScreen(onPick: (AppSection) -> Unit, onSettings: (() -> Unit)? = null) {
    val app = androidx.compose.ui.platform.LocalContext.current.container
    var q by rememberSaveable { mutableStateOf("") }
    val ql = q.trim().lowercase()
    val unread = io.github.enricof64.eri.inbox.Inbox.unread.collectAsState().value
    val spaces = io.github.enricof64.eri.brainshell.spaces.rememberSpaces(app)
    val titles = AppSection.entries.associateWith { stringResource(it.label) }
    val blurbs = AppSection.entries.associateWith { stringResource(it.blurb) }
    val settingsKeywords = stringResource(Res.string.more_settings_keywords)
    val shown = AppSection.entries.filter { !it.inBar && io.github.enricof64.eri.brainshell.spaces.SecondBrainSpaces.offered(it, spaces) }
        .filter { ql.isEmpty() || ql in titles.getValue(it).lowercase() || ql in blurbs.getValue(it).lowercase() }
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
                io.github.enricof64.eri.brainshell.spaces.WorkLensToggle(app, Modifier.padding(top = 6.dp))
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
                BrainTile(titles.getValue(s), blurbs.getValue(s), s.icon, onClick = { onPick(s) }, badge = if (s == AppSection.NOTIFICHE) unread else 0)
            }
            if (withSettings) item(key = "settings") {
                BrainTile(stringResource(Res.string.more_settings), stringResource(Res.string.more_settings_blurb), Icons.Rounded.Settings, onClick = { onSettings?.invoke() })
            }
        }
    }
}
