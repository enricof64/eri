// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.IngestSource
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.IntegrationState
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.IntegrationsUi
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/**
 * Sistema (SPEC 601): ERI's state with «Sync», the services, the memories per person, the connectors, and the links and
 * features of this server. Read only. [appVersion] is the app's own (the header says it; null = not said); [openUrl] opens a
 * link of the web app in the browser (only `https://` ones are ever passed).
 */
@Composable
fun SystemScreen(controller: SystemController, appVersion: String? = null, openUrl: (String) -> Unit = {}) {
    LaunchedEffect(controller) { controller.start() }
    val st by controller.state.collectAsState()
    val ints by controller.integrations.collectAsState()
    Column(Modifier.fillMaxSize()) {
        SectionHeader(
            stringResource(Res.string.life_system_title),
            appVersion?.let { stringResource(Res.string.life_system_subtitle_app, it) } ?: stringResource(Res.string.life_system_subtitle),
        )
        val refreshing = (st as? Load.Loaded)?.refreshing == true
        LoadBox(st, onRefresh = controller::reload) { s ->
            LazyVerticalStaggeredGrid(
                columns = StaggeredGridCells.Adaptive(340.dp),
                contentPadding = PaddingValues(start = Space.margin, end = Space.margin, top = 0.dp, bottom = Space.xxl * 2),
                verticalItemSpacing = Space.cardGap,
                horizontalArrangement = Arrangement.spacedBy(Space.cardGap),
                modifier = Modifier.fillMaxSize(),
            ) {
                item(span = StaggeredGridItemSpan.FullLine) { EriStatusCard(s, refreshing, controller::reload) }
                item { ServicesCard(s) }
                item { MemoriesCard(s) }
                item(span = StaggeredGridItemSpan.FullLine) { IngestCard(s) }
                ints?.let { d -> item(span = StaggeredGridItemSpan.FullLine) { IntegrationsCard(d, openUrl) } }
            }
        }
    }
}

/**
 * ERI status (redesign v1): 52 dp orb + state + last sync + «Sync»;
 * while it syncs the orb thinks (at least ~2 s, so it is seen).
 */
@Composable
private fun EriStatusCard(s: SystemStatus, refreshing: Boolean, onSync: () -> Unit) {
    val c = BrainTheme.colors
    var syncing by remember { mutableStateOf(false) }
    LaunchedEffect(syncing) { if (syncing) { delay(2200); syncing = false } }
    val down = s.services.count { !it.ok }
    val mode = when {
        syncing || refreshing -> OrbMode.THINKING
        down > 0 -> OrbMode.ERROR
        else -> OrbMode.IDLE
    }
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            EriOrb(size = 52.dp, mode = mode, style = OrbStyle.Status)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(
                    when {
                        mode == OrbMode.THINKING -> stringResource(Res.string.life_system_syncing)
                        down == 0 -> stringResource(Res.string.life_system_fine)
                        else -> pluralStringResource(Res.plurals.life_system_down, down, down)
                    },
                    style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s16), color = c.t1,
                )
                val server = stringResource(Res.string.life_system_server, s.serverVersion ?: "?")
                Text(
                    server + (s.lastIngestAt?.let { " · " + stringResource(Res.string.life_system_last_ingest_lower, relativeDayText(it) + " " + timeText(it)) } ?: ""),
                    style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3,
                )
            }
            BrainButton(stringResource(Res.string.life_system_sync), { syncing = true; onSync() }, filled = true, height = 36.dp)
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
    SectionCard(stringResource(Res.string.life_system_services), Icons.Rounded.Dns, if (okCount == s.services.size) BrainTheme.colors.aqua else BrainTheme.colors.rose,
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
                Text(sv.ms?.let { "${it.toInt()} ms" } ?: if (sv.ok) "" else stringResource(Res.string.life_system_down_word), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        s.lastIngestAt?.let { MetaLine(stringResource(Res.string.life_system_last_ingest), relativeDayText(it) + " " + timeText(it)) }
    }
}

@Composable
private fun MemoriesCard(s: SystemStatus) {
    SectionCard(stringResource(Res.string.life_system_memories), Icons.Rounded.Memory, BrainTheme.colors.lilac) {
        if (s.memoriesByUser.isEmpty()) Text("—", color = MaterialTheme.colorScheme.onSurfaceVariant)
        s.memoriesByUser.forEach { (u, n) -> MetaLine(u.replaceFirstChar(Char::titlecase), formatCount(n)) }
    }
}

@Composable
private fun IngestCard(s: SystemStatus) {
    SectionCard(stringResource(Res.string.life_system_connectors), Icons.Rounded.CloudSync, BrainTheme.colors.amber) {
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
                if (!src.configured) add(stringResource(Res.string.life_system_not_configured)) else add(src.status)
                src.lastCompletedAt?.let { add(stringResource(Res.string.life_system_last_run, relativeDayText(it))) }
            }.joinToString(" · ")
            Text(line, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            src.lastError?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.error, maxLines = 2) }
        }
        if (src.docs > 0) Text(pluralStringResource(Res.plurals.life_system_docs, src.docs, formatCount(src.docs)), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun IntegrationsCard(d: Integrations, openUrl: (String) -> Unit) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.life_system_links), Icons.Rounded.Link, BrainTheme.colors.aqua) {
        val groups = IntegrationsUi.groups(d.items)
        groups.forEach { (groupTitle, items) ->
            Text(groupTitle, style = MaterialTheme.typography.labelSmall, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            items.forEach { item -> IntegrationRow(item, d.webBase, openUrl) }
        }
        if (d.errors.isNotEmpty()) {
            Text(
                stringResource(Res.string.life_system_links_missing, d.errors.joinToString(", ")),
                style = MaterialTheme.typography.labelSmall,
                color = c.t3,
                modifier = Modifier.padding(top = Space.sm),
            )
        }
    }
}

@Composable
private fun IntegrationRow(item: Integration, webBase: String?, openUrl: (String) -> Unit) {
    val c = BrainTheme.colors
    val stateColor = when (item.state) {
        IntegrationState.CONNECTED, IntegrationState.PROVIDED_BY_SERVER -> BrainTheme.colors.aqua
        IntegrationState.NEEDS_ACTION -> BrainTheme.colors.rose
        else -> c.t3
    }
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(item.name, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f), color = c.t1)
            Text(IntegrationsUi.stateLabel(item.state), style = MaterialTheme.typography.labelSmall, color = stateColor)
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
                    stringResource(Res.string.life_system_set_up_link, place),
                    style = MaterialTheme.typography.labelSmall,
                    color = stateColor,
                    modifier = Modifier
                        .padding(top = Space.xs)
                        .clickable { if (link.startsWith("https://")) openUrl(link) },
                )
            } else {
                Text(
                    stringResource(Res.string.life_system_set_up, place),
                    style = MaterialTheme.typography.labelSmall,
                    color = c.t3,
                    modifier = Modifier.padding(top = Space.xs),
                )
            }
        }
    }
}
