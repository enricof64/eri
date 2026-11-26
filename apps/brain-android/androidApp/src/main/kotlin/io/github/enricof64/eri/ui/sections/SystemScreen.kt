package io.github.enricof64.eri.ui.sections

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.clickable
import androidx.compose.foundation.background
import androidx.core.net.toUri
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.staggeredgrid.LazyVerticalStaggeredGrid
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridCells
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridItemSpan
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CloudSync
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.IngestSource
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.IntegrationsUi
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.brainshell.sections.SectionHeader

class SystemViewModel(app: AppContainer) : SectionViewModel(app) {
    private val _state = MutableStateFlow<Load<SystemStatus>>(Load.Loading)
    val state: StateFlow<Load<SystemStatus>> = _state.asStateFlow()

    private val _ints = MutableStateFlow<Integrations?>(null)
    val ints: StateFlow<Integrations?> = _ints.asStateFlow()

    /** Debug design gallery: fixed sample data, no server. */
    internal fun preview(s: SystemStatus) { _state.value = Load.Ok(s) }

    init { reload() }
    override fun onProfileChanged() { _state.value = Load.Loading; _ints.value = null; reload() }

    fun reload() {
        (_state.value as? Load.Ok)?.let { ok -> _state.value = ok.copy(refreshing = true) }
        viewModelScope.launch {
            val r = try {
                Load.Ok(repo.api().system())
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                e.toErr("Stato non disponibile")
            }
            _state.update { r }
        }
        viewModelScope.launch {
            try {
                _ints.value = repo.api().integrations()
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                _ints.value = null
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SystemScreen() {
    val app = LocalContext.current.container
    val vm = viewModel { SystemViewModel(app) }
    val st by vm.state.collectAsStateWithLifecycle()
    val ints by vm.ints.collectAsStateWithLifecycle()
    Column(Modifier.fillMaxSize()) {
        SectionHeader("Sistema", "Sola lettura · app ${BuildConfig.VERSION_NAME}")
        LoadBox(st, onRetry = vm::reload) { s, refreshing ->
            PullToRefreshBox(isRefreshing = refreshing, onRefresh = vm::reload, modifier = Modifier.fillMaxSize()) {
                LazyVerticalStaggeredGrid(
                    columns = StaggeredGridCells.Adaptive(340.dp),
                    contentPadding = PaddingValues(start = Space.margin, end = Space.margin, top = 0.dp, bottom = Space.xxl * 2),
                    verticalItemSpacing = Space.cardGap,
                    horizontalArrangement = Arrangement.spacedBy(Space.cardGap),
                    modifier = Modifier.fillMaxSize(),
                ) {
                    item(span = StaggeredGridItemSpan.FullLine) { EriStatusCard(s, refreshing, vm::reload) }
                    item { ServicesCard(s) }
                    item { MemoriesCard(s) }
                    item(span = StaggeredGridItemSpan.FullLine) { IngestCard(s) }
                    ints?.let { d -> item(span = StaggeredGridItemSpan.FullLine) { IntegrationsCard(d) } }
                }
            }
        }
    }
}

/**
 * ERI status (redesign v1): 52 dp orb + state + last sync + «Sincronizza»;
 * while it syncs the orb thinks (at least ~2 s, so it is seen).
 */
@Composable
private fun EriStatusCard(s: SystemStatus, refreshing: Boolean, onSync: () -> Unit) {
    val c = BrainTheme.colors
    var syncing by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    androidx.compose.runtime.LaunchedEffect(syncing) { if (syncing) { kotlinx.coroutines.delay(2200); syncing = false } }
    val down = s.services.count { !it.ok }
    val mode = when {
        syncing || refreshing -> io.github.enricof64.eri.ui.components.OrbMode.THINKING
        down > 0 -> io.github.enricof64.eri.ui.components.OrbMode.ERROR
        else -> io.github.enricof64.eri.ui.components.OrbMode.IDLE
    }
    io.github.enricof64.eri.ui.components.BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            io.github.enricof64.eri.ui.components.EriOrb(size = 52.dp, mode = mode, style = io.github.enricof64.eri.ui.components.OrbStyle.Status)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(
                    when { mode == io.github.enricof64.eri.ui.components.OrbMode.THINKING -> "Sincronizzo…"; down == 0 -> "ERI è in forma"; down == 1 -> "1 servizio non risponde"; else -> "$down servizi non rispondono" },
                    style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle.copy(fontSize = 16.sp), color = c.t1,
                )
                Text(
                    "server ${s.serverVersion ?: "?"}" + (s.lastIngestAt?.let { " · ultimo ingest " + ItFormat.relativeDay(it) + " " + ItFormat.time(it) } ?: ""),
                    style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = 11.sp), color = c.t3,
                )
            }
            io.github.enricof64.eri.ui.components.BrainButton("Sincronizza", { syncing = true; onSync() }, filled = true, height = 36.dp)
        }
    }
}

@Composable
private fun Dot(ok: Boolean?) {
    val c = when (ok) { true -> BrainTheme.colors.aqua; false -> BrainTheme.colors.rose; null -> BrainTheme.colors.t3 }
    Box(Modifier.size(8.dp).clip(CircleShape).background(c))
}

@Composable
private fun ServicesCard(s: SystemStatus) {
    val okCount = s.services.count { it.ok }
    SectionCard("Servizi", Icons.Rounded.Dns, if (okCount == s.services.size) BrainTheme.colors.aqua else BrainTheme.colors.rose,
        trailing = { Tag("$okCount/${s.services.size}", if (okCount == s.services.size) BrainTheme.colors.aqua else BrainTheme.colors.rose) }) {
        s.servicesError?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
            Dot(true); Spacer(Modifier.width(Space.sm))
            Text("brain-assist", style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
            Text(s.serverVersion ?: "?", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        s.services.forEach { sv ->
            Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
                Dot(sv.ok); Spacer(Modifier.width(Space.sm))
                Text(sv.name, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                Text(sv.ms?.let { "${it.toInt()} ms" } ?: if (sv.ok) "" else "giù", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        s.lastIngestAt?.let { MetaLine("Ultimo ingest", ItFormat.relativeDay(it) + " " + ItFormat.time(it)) }
    }
}

@Composable
private fun MemoriesCard(s: SystemStatus) {
    SectionCard("Memorie", Icons.Rounded.Memory, BrainTheme.colors.lilac) {
        if (s.memoriesByUser.isEmpty()) Text("—", color = MaterialTheme.colorScheme.onSurfaceVariant)
        s.memoriesByUser.forEach { (u, n) -> MetaLine(u.replaceFirstChar(Char::titlecase), "%,d".format(n).replace(',', '.')) }
    }
}

@Composable
private fun IngestCard(s: SystemStatus) {
    SectionCard("Connettori e ingest", Icons.Rounded.CloudSync, BrainTheme.colors.amber) {
        s.ingestError?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
        val sorted = s.sources.sortedWith(compareBy<IngestSource>({ !it.configured }, { it.label.lowercase() }))
        sorted.forEach { src -> SourceRow(src) }
    }
}

@Composable
private fun SourceRow(src: IngestSource) {
    val ok: Boolean? = if (!src.configured) null else src.healthy
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Dot(ok); Spacer(Modifier.width(Space.sm))
        Column(Modifier.weight(1f)) {
            Text(src.label, style = MaterialTheme.typography.bodyMedium, color = if (src.configured) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant)
            val line = buildList {
                if (!src.configured) add("non configurato") else add(src.status)
                src.lastCompletedAt?.let { add("ultimo giro " + ItFormat.relativeDay(it)) }
            }.joinToString(" · ")
            Text(line, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            src.lastError?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error, maxLines = 2) }
        }
        if (src.docs > 0) Text("%,d doc".format(src.docs).replace(',', '.'), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun IntegrationsCard(d: Integrations) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    SectionCard("Collegamenti e funzioni", Icons.Rounded.Link, BrainTheme.colors.aqua) {
        val groups = IntegrationsUi.groups(d.items)
        groups.forEach { (groupTitle, items) ->
            Text(groupTitle, style = MaterialTheme.typography.labelSmall, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            items.forEach { item ->
                IntegrationRow(item, d.webBase, ctx)
            }
        }
        if (d.errors.isNotEmpty()) {
            Text(
                "Alcune parti non sono disponibili: ${d.errors.joinToString(", ")}",
                style = MaterialTheme.typography.labelSmall,
                color = c.t3,
                modifier = Modifier.padding(top = Space.sm),
            )
        }
    }
}

@Composable
private fun IntegrationRow(item: Integration, webBase: String?, ctx: Context) {
    val c = BrainTheme.colors
    val stateColor = when (item.state) {
        io.github.enricof64.eri.shared.model.IntegrationState.CONNECTED,
        io.github.enricof64.eri.shared.model.IntegrationState.PROVIDED_BY_SERVER -> BrainTheme.colors.aqua
        io.github.enricof64.eri.shared.model.IntegrationState.NEEDS_ACTION -> BrainTheme.colors.rose
        else -> c.t3
    }
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(item.name, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f), color = c.t1)
            Text(
                IntegrationsUi.stateLabel(item.state),
                style = MaterialTheme.typography.labelSmall,
                color = stateColor,
            )
        }
        if (item.message.isNotBlank()) {
            Text(item.message, style = MaterialTheme.typography.labelSmall, color = c.t3)
        }
        item.note?.takeIf { it.isNotBlank() }?.let { note ->
            Text(note, style = MaterialTheme.typography.labelSmall, color = c.t3)
        }
        IntegrationsUi.placeLabel(item.route)?.let { place ->
            val link = IntegrationsUi.webLink(webBase, item)
            if (link != null) {
                Text(
                    "Configurato in $place ›",
                    style = MaterialTheme.typography.labelSmall,
                    color = stateColor,
                    modifier = Modifier
                        .padding(top = Space.xs)
                        .clickable { ctx.openInBrowser(link) },
                )
            } else {
                Text(
                    "Configurato in $place",
                    style = MaterialTheme.typography.labelSmall,
                    color = c.t3,
                    modifier = Modifier.padding(top = Space.xs),
                )
            }
        }
    }
}

/** A link in the browser (only https). */
private fun Context.openInBrowser(url: String) {
    if (!url.startsWith("https://")) return
    runCatching {
        startActivity(Intent(Intent.ACTION_VIEW, url.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
