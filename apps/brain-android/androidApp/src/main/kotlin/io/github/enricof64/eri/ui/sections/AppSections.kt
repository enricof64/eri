package io.github.enricof64.eri.ui.sections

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

/**
 * Gruppi della griglia «Altro» (redesign v1: OGGI / CONOSCENZA / SISTEMA).
 * Le sezioni che il design non prevede (Task, Diario, Chiamate, Mappa,
 * Documenti) stanno nel gruppo più vicino: niente si perde.
 */
enum class SectionGroup(val label: String) {
    OGGI("Oggi"),
    CONOSCENZA("Conoscenza"),
    SISTEMA("Sistema"),
}

/**
 * Le sezioni dell'app. `OGGI` ed `ERI` restano quelle di prima (HomeScreen
 * le disegna come sempre); le altre sono in questo pacchetto.
 * `inBar` = nella barra in basso del telefono e nel rail (le primarie); le
 * altre stanno sotto "Altro", raggruppate per [SectionGroup].
 * L'ordine conta: 0 = Oggi, 1 = ERI (deep link e notifiche).
 */
enum class AppSection(
    val label: String,
    val icon: ImageVector,
    val inBar: Boolean,
    val blurb: String,
    val group: SectionGroup,
) {
    OGGI("Oggi", Icons.Rounded.WbSunny, true, "La giornata", SectionGroup.OGGI),
    ERI("ERI", Icons.Rounded.AutoAwesome, true, "Chiedi", SectionGroup.OGGI),
    CALENDARIO("Agenda", Icons.Rounded.CalendarMonth, true, "Settimana e mese, dal calendario di casa", SectionGroup.OGGI),
    MEMORIE("Memorie", Icons.Rounded.Psychology, true, "Cosa sa di te", SectionGroup.CONOSCENZA),
    DIARIO("Diario", Icons.Rounded.AutoStories, false, "Giorno per giorno, anche a voce", SectionGroup.OGGI),
    TASK("Task", Icons.Rounded.TaskAlt, false, "Cose da fare", SectionGroup.OGGI),
    NEWS("News", Icons.Rounded.Description, false, "Le notizie dai tuoi feed, filtrate", SectionGroup.OGGI),
    NOTIFICHE("Notifiche", Icons.Rounded.Notifications, false, "Avvisi e brief di ERI", SectionGroup.OGGI),
    CONTATTI("Contatti", Icons.Rounded.Group, false, "Persone, note, compleanni", SectionGroup.CONOSCENZA),
    CHIAMATE("Chiamate", Icons.Rounded.Call, false, "Riassunti delle telefonate", SectionGroup.CONOSCENZA),
    MAPPA("Mappa", Icons.Rounded.Map, false, "Dove sei stato, e le foto", SectionGroup.CONOSCENZA),
    FINANZA("Finanza", Icons.Rounded.AccountBalanceWallet, false, "Patrimonio, conti, andamento", SectionGroup.OGGI),
    SALUTE("Salute", Icons.Rounded.Favorite, false, "Recupero, sonno, sforzo", SectionGroup.OGGI),
    DOCUMENTI("Documenti", Icons.Rounded.Description, false, "Paperless, Nextcloud, note", SectionGroup.CONOSCENZA),
    WIKI("Wiki", Icons.AutoMirrored.Rounded.MenuBook, false, "I taccuini di SiYuan", SectionGroup.CONOSCENZA),
    GRAFO("Grafo", Icons.Rounded.Hub, false, "Chi e cosa è collegato", SectionGroup.CONOSCENZA),
    SISTEMA("Sistema", Icons.Rounded.Memory, false, "Servizi e connettori", SectionGroup.SISTEMA),
    /** SPEC §56: Personale e spazi di lavoro; shown only when the server has spaces on. */
    SPAZI("Spazi", Icons.Rounded.Workspaces, false, "Personale e lavoro", SectionGroup.SISTEMA),
}

/** Voce "Altro" della barra in basso (non è una sezione). */
val MoreIcon: ImageVector = Icons.Rounded.GridView

/** Il contenuto di una sezione "nuova" (non OGGI/ERI). */
@Composable
fun SectionContent(section: AppSection, modifier: Modifier = Modifier) {
    // SPEC §56: inside a work space a personal section says so instead of showing personal data
    if (io.github.enricof64.eri.ui.spaces.activeWorkSpace() != null && section !in io.github.enricof64.eri.ui.spaces.SecondBrainSpaces.SPACE_AWARE) {
        io.github.enricof64.eri.ui.spaces.PersonalOnly(section.label, modifier)
        return
    }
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
    val shown = AppSection.entries.filter { !it.inBar && io.github.enricof64.eri.ui.spaces.SecondBrainSpaces.offered(it, spaces) }
        .filter { ql.isEmpty() || ql in it.label.lowercase() || ql in it.blurb.lowercase() }
    val settingsShown = onSettings != null && (ql.isEmpty() || ql in "impostazioni tema profili assistente")
    LazyVerticalGrid(
        GridCells.Adaptive(156.dp),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = Space.xxl),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(span = { GridItemSpan(maxLineSpan) }, key = "head") {
            Column(Modifier.padding(start = 4.dp, top = 22.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("Il tuo Brain", style = BrainType.screenTitle, color = BrainTheme.colors.t1)
                Text("Tutte le sezioni", style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                io.github.enricof64.eri.ui.spaces.SecondBrainSpaceSwitcher(Modifier.padding(top = 6.dp))
                Spacer(Modifier.height(10.dp))
                BrainSearchField(q, { q = it }, "Cerca una sezione…")
            }
        }
        SectionGroup.entries.forEach { g ->
            val inGroup = shown.filter { it.group == g }.sortedBy { ALTRO_ORDER.indexOf(it) }
            val withSettings = g == SectionGroup.SISTEMA && settingsShown
            if (inGroup.isEmpty() && !withSettings) return@forEach
            item(span = { GridItemSpan(maxLineSpan) }, key = "g" + g.name) {
                Overline(g.label, Modifier.padding(start = 4.dp, top = 12.dp))
            }
            items(inGroup, key = { it.name }) { s ->
                BrainTile(s.label, s.blurb, s.icon, onClick = { onPick(s) }, badge = if (s == AppSection.NOTIFICHE) unread else 0)
            }
            if (withSettings) item(key = "settings") {
                BrainTile("Impostazioni", "Profili, tema, assistente", Icons.Rounded.Settings, onClick = { onSettings?.invoke() })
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
