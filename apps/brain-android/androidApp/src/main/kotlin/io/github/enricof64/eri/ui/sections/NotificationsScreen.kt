package io.github.enricof64.eri.ui.sections

import io.github.enricof64.eri.ui.AppText
import androidx.annotation.StringRes
import io.github.enricof64.eri.R
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.DoneAll
import androidx.compose.material.icons.rounded.Forum
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.container
import io.github.enricof64.eri.inbox.Inbox
import io.github.enricof64.eri.inbox.InboxPrefsStorage
import io.github.enricof64.eri.approvals.ApprovalsCore
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.InboxCache
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.model.InboxDay
import io.github.enricof64.eri.shared.model.InboxLogic
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.pluralStringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.today.resources.*
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.sections.SectionHeader
import io.github.enricof64.eri.brainshell.sections.SnackMessage

/** Filtro dell'elenco: tutte, solo non lette, o una categoria. */
private const val UNREAD = "unread"

data class InboxUi(
    val list: Load<List<InboxNotification>> = Load.Loading,
    val nextBefore: Double? = null,
    val loadingMore: Boolean = false,
    /** null = tutte; [UNREAD]; oppure la chiave di una categoria. */
    val filter: String? = null,
    /** L'elenco mostrato viene dalla cache locale (server irraggiungibile). */
    val offline: Boolean = false,
    val expanded: Set<String> = emptySet(),
    /** Aperta da una notifica del cassetto: evidenziata e scrollata in vista. */
    val focus: String? = null,
    val message: String? = null,
    /** P9 ops: richieste di ERI in attesa di Approva/Nega (vuoto se il profilo non approva). */
    val approvals: List<ApprovalRequest> = emptyList(),
)

class NotificationsViewModel(app: AppContainer, ctx: android.content.Context) : SectionViewModel(app) {
    private val _state = MutableStateFlow(InboxUi())
    val state: StateFlow<InboxUi> = _state.asStateFlow()
    private val cache = InboxCache(InboxPrefsStorage(ctx))
    private var job: Job? = null

    /** Debug design gallery: fixed sample data, no server. */
    internal fun preview(list: List<InboxNotification>) { job?.cancel(); _state.update { it.copy(list = Load.Ok(list), offline = false) } }

    init {
        showCache()
        reload()
        // Push arrivata (o letta dal cassetto) mentre la sezione è aperta: si ricarica.
        viewModelScope.launch { Inbox.changes.collect { reload() } }
    }

    override fun onProfileChanged() { _state.value = InboxUi(); showCache(); reload() }

    private val profileId: String? get() = app.profiles.state.value.active?.id

    private fun showCache() {
        val pid = profileId ?: return
        if (_state.value.filter != null) return
        cache.load(pid)?.let { p -> _state.update { it.copy(list = Load.Ok(p.results, refreshing = true), nextBefore = p.nextBefore) } }
    }

    private val items: List<InboxNotification> get() = (_state.value.list as? Load.Ok)?.data ?: emptyList()

    /** La prima pagina senza filtri è anche la cache offline. */
    private fun persist() {
        val pid = profileId ?: return
        if (_state.value.filter == null) cache.save(pid, InboxPage(items, _state.value.nextBefore, Inbox.unread.value))
    }

    fun reload() {
        job?.cancel()
        val prev = _state.value.list as? Load.Ok
        _state.update { it.copy(list = prev?.copy(refreshing = true) ?: Load.Loading) }
        val f = _state.value.filter
        refreshApprovals()
        job = viewModelScope.launch {
            try {
                val page = repo.api().notifications(unread = f == UNREAD, category = f?.takeIf { it != UNREAD })
                Inbox.setUnread(page.unread)
                _state.update { it.copy(list = Load.Ok(page.results), nextBefore = page.nextBefore, offline = false) }
                if (f == null) profileId?.let { cache.save(it, page) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val shown = (_state.value.list as? Load.Ok)?.data
                if (shown != null) _state.update { it.copy(list = Load.Ok(shown), offline = true) }
                else _state.update { it.copy(list = e.toErr(AppText.s(R.string.notif_unavailable))) }
            }
        }
    }

    /**
     * Richieste di approvazione in attesa. Un profilo che non approva (403) o
     * un server senza approvazioni (503) danno semplicemente un elenco vuoto.
     */
    fun refreshApprovals() {
        viewModelScope.launch {
            val list = try {
                repo.api().approvals("pending").results
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                emptyList()
            }
            _state.update { it.copy(approvals = list) }
        }
    }

    fun loadMore() {
        val before = _state.value.nextBefore ?: return
        if (_state.value.loadingMore) return
        val f = _state.value.filter
        _state.update { it.copy(loadingMore = true) }
        guard({ msg -> _state.update { it.copy(loadingMore = false, message = msg) } }) {
            val page = repo.api().notifications(unread = f == UNREAD, category = f?.takeIf { it != UNREAD }, before = before)
            _state.update { it.copy(list = Load.Ok(InboxLogic.append(items, page.results)), nextBefore = page.nextBefore, loadingMore = false) }
        }
    }

    fun setFilter(f: String?) {
        if (f == _state.value.filter) return
        _state.update { it.copy(filter = f, list = Load.Loading, nextBefore = null) }
        if (f == null) showCache()
        reload()
    }

    fun toggleExpand(id: String) = _state.update {
        it.copy(expanded = if (id in it.expanded) it.expanded - id else it.expanded + id)
    }

    fun markRead(n: InboxNotification) {
        if (n.read) return
        _state.update { it.copy(list = Load.Ok(InboxLogic.markRead(items, n.id))) }
        Inbox.setUnread(Inbox.unread.value - 1)
        guard({ /* resta letta qui; il server si allinea al prossimo caricamento */ }) {
            Inbox.setUnread(repo.api().markNotificationRead(n.id).unread)
            persist()
        }
    }

    /** Aperta da fuori (notifica senza deep link): segnata letta, espansa ed evidenziata. */
    fun focus(id: String) {
        _state.update { it.copy(focus = id, expanded = it.expanded + id) }
        items.firstOrNull { it.id == id }?.let { markRead(it) } ?: guard({}) {
            Inbox.setUnread(repo.api().markNotificationRead(id).unread)
            reload()
        }
    }

    fun clearFocus() = _state.update { it.copy(focus = null) }

    fun markAllRead() {
        val before = items
        _state.update { it.copy(list = Load.Ok(InboxLogic.markAllRead(items))) }
        Inbox.setUnread(0)
        guard({ msg -> _state.update { it.copy(list = Load.Ok(before), message = msg) }; Inbox.refreshAsync(app) }) {
            repo.api().markAllNotificationsRead()
            persist()
            _state.update { it.copy(message = AppText.s(R.string.notif_all_marked)) }
        }
    }

    fun delete(n: InboxNotification) {
        val before = items
        _state.update { it.copy(list = Load.Ok(before.filter { x -> x.id != n.id })) }
        if (!n.read) Inbox.setUnread(Inbox.unread.value - 1)
        guard({ msg -> _state.update { it.copy(list = Load.Ok(before), message = msg) }; Inbox.refreshAsync(app) }) {
            Inbox.setUnread(repo.api().deleteNotification(n.id).unread)
            persist()
        }
    }

    fun consumeMessage() = _state.update { it.copy(message = null) }
}

// ── Aspetto delle categorie ─────────────────────────────────────────────────

@StringRes
private fun InboxCategory.labelRes(): Int = when (this) {
    InboxCategory.BRIEFING -> R.string.notif_cat_briefing
    InboxCategory.REMINDER -> R.string.notif_cat_reminder
    InboxCategory.ALERT -> R.string.notif_cat_alert
    InboxCategory.MESSAGE -> R.string.notif_cat_message
    InboxCategory.JOB -> R.string.notif_cat_system
    InboxCategory.APPROVAL -> R.string.notif_cat_approval
}

private fun InboxCategory.icon(): ImageVector = when (this) {
    InboxCategory.BRIEFING -> Icons.Rounded.WbSunny
    InboxCategory.REMINDER -> Icons.Rounded.Alarm
    InboxCategory.ALERT -> Icons.Rounded.Warning
    InboxCategory.MESSAGE -> Icons.Rounded.Forum
    InboxCategory.JOB -> Icons.Rounded.Build
    InboxCategory.APPROVAL -> Icons.Rounded.Dns
}

@androidx.compose.runtime.Composable @androidx.compose.runtime.ReadOnlyComposable
private fun InboxCategory.color(): Color = when (this) {
    InboxCategory.BRIEFING -> BrainTheme.colors.amber
    InboxCategory.REMINDER -> BrainTheme.colors.rose
    InboxCategory.ALERT -> BrainTheme.colors.rose
    InboxCategory.MESSAGE -> BrainTheme.colors.aqua
    InboxCategory.JOB -> BrainTheme.colors.lilac
    InboxCategory.APPROVAL -> BrainTheme.colors.amber
}

// ── Richieste di approvazione in attesa (P9 ops) ────────────────────────────

@Composable
private fun PendingApprovals(list: List<ApprovalRequest>, onRefresh: () -> Unit, onOpen: (ApprovalRequest) -> Unit) {
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    // Conto alla rovescia; scaduta una richiesta (o ogni 15 s) si rilegge l'elenco.
    LaunchedEffect(list) {
        var ticks = 0
        var expiredSeen = false
        while (true) {
            kotlinx.coroutines.delay(1000)
            now = System.currentTimeMillis()
            ticks++
            val expired = list.any { !ApprovalLogic.canDecide(it.status, it.expiresMillis, now) }
            if (ticks % 15 == 0 || (expired && !expiredSeen)) onRefresh()
            expiredSeen = expired
        }
    }
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)) {
        Text(stringResource(Res.string.notif_permission_title), style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(bottom = Space.xs))
        list.forEach { r ->
            Surface(
                shape = MaterialTheme.shapes.large,
                color = MaterialTheme.colorScheme.secondaryContainer,
                modifier = Modifier.fillMaxWidth().padding(vertical = Space.xs).clickable { onOpen(r) },
            ) {
                Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Dns, null, tint = InboxCategory.APPROVAL.color(), modifier = Modifier.size(24.dp))
                    Spacer(Modifier.width(Space.md))
                    Column(Modifier.weight(1f)) {
                        Text(r.text.replaceFirstChar { it.uppercase() } + "?", style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.SemiBold)
                        Text(stringResource(Res.string.notif_expires_in, r.requester, ApprovalLogic.countdown(r.expiresMillis, now)),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    TextButton(onClick = { onOpen(r) }) { Text(stringResource(Res.string.notif_reply)) }
                }
            }
        }
    }
}

// the device locale, read per call: it can change while the app runs
private val dayFmt get() = DateTimeFormatter.ofPattern("EEEE d MMMM", Locale.getDefault()) // i18n-ok: date pattern
private val dayYearFmt get() = DateTimeFormatter.ofPattern("EEEE d MMMM yyyy", Locale.getDefault()) // i18n-ok: date pattern
private val hmFmt get() = DateTimeFormatter.ofPattern("HH:mm", Locale.getDefault())

private fun localDate(millis: Long): LocalDate = Instant.ofEpochMilli(millis).atZone(ZoneId.systemDefault()).toLocalDate()

private fun dayLabel(key: String): String {
    val d = runCatching { LocalDate.parse(key) }.getOrNull() ?: return key
    val today = LocalDate.now()
    return when (d) {
        today -> AppText.s(R.string.nav_today)
        today.minusDays(1) -> AppText.s(R.string.notif_yesterday)
        else -> (if (d.year == today.year) d.format(dayFmt) else d.format(dayYearFmt)).replaceFirstChar { it.uppercase() }
    }
}

private fun timeLabel(n: InboxNotification): String =
    Instant.ofEpochMilli(n.createdAtMillis).atZone(ZoneId.systemDefault()).format(hmFmt)

// ── Schermata ───────────────────────────────────────────────────────────────

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NotificationsScreen() {
    val ctx = LocalContext.current
    val app = ctx.container
    val vm = viewModel { NotificationsViewModel(app, ctx.applicationContext) }
    val ui by vm.state.collectAsStateWithLifecycle()
    val unread by Inbox.unread.collectAsStateWithLifecycle()
    SnackMessage(ui.message, vm::consumeMessage)

    // brain://notifications/<id> (tocco su una notifica senza deep link)
    val navArg by SectionNav.arg.collectAsStateWithLifecycle()
    LaunchedEffect(navArg) {
        val r = navArg ?: return@LaunchedEffect
        if (r.section == AppSection.NOTIFICHE) {
            r.notificationId?.let { vm.focus(it) }
            SectionNav.consumeArg(r)
        }
    }

    fun open(n: InboxNotification) {
        vm.markRead(n)
        val link = n.deepLink
        val route = BrainRoute.parse(link)
        when {
            // Un link che riporta qui (o nessun link) apre il testo intero sul posto.
            link == null || route is BrainRoute.Notifications -> vm.toggleExpand(n.id)
            // Il briefing e le altre conversazioni si aprono in ERI Chat; senza l'app
            // (o con un id non valido) il testo intero resta qui, aperto sul posto.
            route is BrainRoute.Chat -> if (!io.github.enricof64.eri.chat.ChatHandoff.open(ctx, route.conversationId)) vm.toggleExpand(n.id)
            else -> runCatching { ctx.startActivity(Notifier.openIntent(ctx, link, n.id)) }
        }
    }

    Column(Modifier.fillMaxSize()) {
        SectionHeader(
            stringResource(TodayRes.string.nav_notifications),
            if (unread > 0) pluralStringResource(Res.plurals.notif_unread_count, unread, unread) else stringResource(Res.string.notif_all_read),
        ) {
            io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.notif_mark_read), vm::markAllRead, filled = false, icon = Icons.Rounded.DoneAll, height = 36.dp, enabled = unread > 0)
        }
        val unreadLabel = stringResource(Res.string.notif_unread)
        val catLabels = InboxCategory.entries.associate { it.key to stringResource(it.labelRes()) } + (UNREAD to unreadLabel)
        ChipRow(
            items = listOf(UNREAD) + InboxCategory.entries.map { it.key },
            selected = ui.filter,
            label = { catLabels[it] ?: it },
            onSelect = vm::setFilter,
            allLabel = stringResource(Res.string.notif_all),
        )
        if (ui.approvals.isNotEmpty()) {
            PendingApprovals(ui.approvals, onRefresh = vm::refreshApprovals) { r ->
                runCatching { ctx.startActivity(ApprovalsCore.detailIntent(ctx, r.id, app.profiles.state.value.active?.id, r.nonce)) }
            }
        }
        if (ui.offline) OfflineBanner()
        LoadBox(ui.list, onRetry = vm::reload) { list, refreshing ->
            PullToRefreshBox(isRefreshing = refreshing, onRefresh = vm::reload, modifier = Modifier.fillMaxSize()) {
                if (list.isEmpty()) {
                    EmptyHint(
                        Icons.Rounded.Notifications,
                        if (ui.filter == null) stringResource(Res.string.notif_empty)
                        else stringResource(Res.string.notif_empty_filter),
                    )
                } else {
                    val days = remember(list) { InboxLogic.groupByDay(list) { localDate(it).toString() } }
                    val listState = rememberLazyListState()
                    LaunchedEffect(ui.focus, days) {
                        val id = ui.focus ?: return@LaunchedEffect
                        indexOf(days, id)?.let { listState.animateScrollToItem(it); vm.clearFocus() }
                    }
                    LazyColumn(Modifier.fillMaxSize(), state = listState, contentPadding = ListBottomPadding) {
                        days.forEach { day ->
                            item(key = "h-${day.key}") { InboxDayHeader(day.key) }
                            items(day.items, key = { it.id }) { n ->
                                SwipeToDelete(onDelete = { vm.delete(n) }) {
                                    InboxCard(
                                        n,
                                        expanded = n.id in ui.expanded,
                                        onOpen = { open(n) },
                                        onToggle = { vm.markRead(n); vm.toggleExpand(n.id) },
                                    )
                                }
                            }
                        }
                        if (ui.nextBefore != null) item(key = "more") {
                            Box(Modifier.fillMaxWidth().padding(Space.lg), contentAlignment = Alignment.Center) {
                                if (ui.loadingMore) CircularProgressIndicator(Modifier.size(28.dp))
                                else OutlinedButton(onClick = vm::loadMore) { Text(stringResource(Res.string.notif_load_older)) }
                            }
                        }
                    }
                }
            }
        }
    }
}

/** Posizione nell'elenco piatto (intestazioni di giorno comprese). */
private fun indexOf(days: List<InboxDay>, id: String): Int? {
    var i = 0
    for (d in days) {
        i++ // intestazione
        val j = d.items.indexOfFirst { it.id == id }
        if (j >= 0) return i + j
        i += d.items.size
    }
    return null
}

@Composable
private fun OfflineBanner() {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)
            .clip(RoundedCornerShape(12.dp)).background(MaterialTheme.colorScheme.surfaceContainerHigh)
            .padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.CloudOff, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(Space.sm))
        Text(stringResource(Res.string.notif_offline), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun InboxDayHeader(key: String) {
    Text(
        dayLabel(key).uppercase(),
        style = io.github.enricof64.eri.ui.theme.BrainType.overline,
        color = BrainTheme.colors.t3,
        modifier = Modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 6.dp),
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SwipeToDelete(onDelete: () -> Unit, content: @Composable () -> Unit) {
    val state = rememberSwipeToDismissBoxState(confirmValueChange = { v ->
        if (v == SwipeToDismissBoxValue.EndToStart) { onDelete(); true } else false
    })
    SwipeToDismissBox(
        state = state,
        enableDismissFromStartToEnd = false,
        backgroundContent = {
            Box(
                Modifier.fillMaxSize().padding(horizontal = Space.gutter, vertical = Space.xs)
                    .clip(MaterialTheme.shapes.large).background(MaterialTheme.colorScheme.errorContainer)
                    .padding(horizontal = Space.lg),
                contentAlignment = Alignment.CenterEnd,
            ) { Icon(Icons.Rounded.Delete, contentDescription = stringResource(Res.string.action_delete), tint = MaterialTheme.colorScheme.onErrorContainer) }
        },
    ) { content() }
}

@Composable
private fun InboxCard(n: InboxNotification, expanded: Boolean, onOpen: () -> Unit, onToggle: () -> Unit) {
    val cat = n.kind
    val accent = cat.color()
    var overflows by remember(n.id) { mutableStateOf(false) }
    // redesign v1: s1 card (radius 22, `line`); read = like the screen (bg) with t2 text; 36 dp s2 icon tile
    val c = BrainTheme.colors
    Surface(
        shape = RoundedCornerShape(22.dp),
        // opaque bg (not transparent): the swipe-to-delete background must not show through
        color = if (n.read) c.bg else c.s1,
        contentColor = if (n.read) c.t2 else c.t1,
        border = androidx.compose.foundation.BorderStroke(1.dp, c.line),
        modifier = Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 5.dp).widthIn(max = 900.dp).clickable(onClick = onOpen),
    ) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 14.dp)) {
            Box(
                Modifier.size(36.dp).clip(RoundedCornerShape(12.dp)).background(c.s2),
                contentAlignment = Alignment.Center,
            ) { Icon(cat.icon(), contentDescription = cat.label, tint = c.t2, modifier = Modifier.size(20.dp)) }
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        n.title,
                        style = MaterialTheme.typography.titleSmall,
                        color = if (n.read) c.t2 else c.t1,
                        fontWeight = if (n.read) FontWeight.Normal else FontWeight.SemiBold,
                        maxLines = if (expanded) Int.MAX_VALUE else 2,
                        modifier = Modifier.weight(1f),
                    )
                    Spacer(Modifier.width(Space.sm))
                    Text(timeLabel(n), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (!n.read) {
                        Spacer(Modifier.width(6.dp))
                        Box(Modifier.size(8.dp).clip(CircleShape).background(c.t1))
                    }
                }
                if (n.body.isNotBlank()) {
                    Spacer(Modifier.height(2.dp))
                    Text(
                        n.body,
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = if (expanded) Int.MAX_VALUE else 3,
                        onTextLayout = { r -> if (!expanded) overflows = r.hasVisualOverflow },
                    )
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.xs)) {
                    Tag(stringResource(cat.labelRes()), accent)
                    if (n.undelivered) Tag(stringResource(Res.string.notif_undelivered), MaterialTheme.colorScheme.error)
                    Spacer(Modifier.weight(1f))
                    if (overflows || expanded) {
                        TextButton(onClick = onToggle) { Text(stringResource(if (expanded) R.string.action_collapse else R.string.action_show_all)) }
                    }
                }
            }
        }
    }
}
