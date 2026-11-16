package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallMade
import androidx.compose.material.icons.automirrored.rounded.CallReceived
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainListRow
import io.github.enricof64.eri.ui.components.BrainRing
import io.github.enricof64.eri.ui.components.BrainSparkline
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import kotlin.math.abs
import kotlin.math.roundToInt

/** Whole-euro text with the language's separators: «12.345 €» / «€12,345». */
@Composable
private fun euro(v: Double): String {
    val sep = stringResource(Res.string.fin_thousands)
    val s = abs(v.roundToInt()).toString()
    val out = StringBuilder()
    s.forEachIndexed { i, ch -> if (i > 0 && (s.length - i) % 3 == 0) out.append(sep); out.append(ch) }
    return stringResource(Res.string.fin_money, (if (v < 0) "-" else "") + out)
}

// ── Finanza ─────────────────────────────────────────────────────────────────

@Composable
fun FinanceSection(backend: SectionsBackend) {
    val scope = rememberCoroutineScope()
    val loader = remember(backend) { Loader(scope) { backend.finance() } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    SectionFrame(stringResource(Res.string.sec_finance_title)) {
        LoadBox(load, loader::refresh) { f: Finance ->
            val c = BrainTheme.colors
            val ch = f.change30d
            val trend = if ((ch?.delta ?: 0.0) >= 0) c.aqua else c.rose
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = Space.margin, end = Space.margin, bottom = Space.xxl), verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
                item {
                    BrainCard {
                        Overline(stringResource(Res.string.sec_finance_total))
                        Spacer(Modifier.height(8.dp))
                        Text(euro(f.total), style = BrainType.display, color = c.t1)
                        if (ch != null) Text((if (ch.delta >= 0) "+" else "−") + euro(abs(ch.delta)) + " · " + stringResource(Res.string.sec_finance_30d), style = BrainType.label, color = trend, modifier = Modifier.padding(top = 4.dp))
                        if (f.history.size >= 2) {
                            Spacer(Modifier.height(14.dp))
                            BrainSparkline(f.history.map { it.value }, trend, Modifier.fillMaxWidth().height(64.dp))
                        }
                    }
                }
                if (f.groups.isNotEmpty()) item {
                    BrainCard {
                        Overline(stringResource(Res.string.sec_finance_groups))
                        f.groups.forEach { g ->
                            Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text(g.name.orEmpty(), style = BrainType.body, color = c.t1)
                                Text(euro(g.value), style = BrainType.mono, color = c.t2)
                            }
                        }
                    }
                }
                if (f.activeAccounts.isNotEmpty()) item {
                    BrainCard {
                        Overline(stringResource(Res.string.sec_finance_accounts))
                        f.activeAccounts.forEach { a ->
                            Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text(a.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                                Text(euro(a.value), style = BrainType.mono, color = c.t2)
                            }
                        }
                    }
                }
            }
        }
    }
}

// ── Salute ──────────────────────────────────────────────────────────────────

@Composable
fun HealthSection(backend: SectionsBackend) {
    val scope = rememberCoroutineScope()
    val loader = remember(backend) { Loader(scope) { backend.health() } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    SectionFrame(stringResource(Res.string.sec_health_title)) {
        LoadBox(load, loader::refresh) { h: Health ->
            val c = BrainTheme.colors
            if (h.latest.isEmpty()) EmptyText(stringResource(Res.string.sec_health_empty))
            else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = Space.margin, end = Space.margin, bottom = Space.xxl), verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
                item {
                    BrainCard {
                        Row(Modifier.fillMaxWidth()) {
                            listOf(
                                Triple("recovery", stringResource(Res.string.sec_health_recovery), 100.0 to c.aqua),
                                Triple("sleep", stringResource(Res.string.sec_health_sleep), 100.0 to c.lilac),
                                Triple("strain", stringResource(Res.string.sec_health_strain), 21.0 to c.amber),
                            ).forEach { (key, label, scale) ->
                                val s = h.latest[key] ?: return@forEach
                                Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                    BrainRing(((s.value ?: 0.0) / scale.first).toFloat(), scale.second, size = 88.dp) {
                                        Text("${s.value?.roundToInt() ?: "—"}" + if (scale.first == 100.0) "%" else "", style = BrainType.cardTitle.copy(fontSize = 16.sp), color = c.t1)
                                    }
                                    Text(label, style = BrainType.label, color = c.t2)
                                }
                            }
                        }
                    }
                }
                items(h.series.entries.toList().filter { it.value.size >= 2 }, key = { it.key }) { (key, points) ->
                    BrainCard {
                        Overline(key.replaceFirstChar { it.uppercase() })
                        Spacer(Modifier.height(8.dp))
                        BrainSparkline(points.mapNotNull { it.value }, c.t1, Modifier.fillMaxWidth().height(56.dp))
                    }
                }
            }
        }
    }
}

// ── Chiamate ────────────────────────────────────────────────────────────────

@Composable
fun CallsSection(backend: SectionsBackend) {
    val scope = rememberCoroutineScope()
    val loader = remember(backend) { Loader(scope) { backend.calls() } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    var open by remember { mutableStateOf<CallRecord?>(null) }
    val sel = open
    if (sel != null) {
        DetailPage(sel.label, { open = null }) {
            val t = BrainTheme.colors
            Text(sel.label, style = BrainType.screenTitle, color = t.t1)
            sel.startedAt?.take(16)?.replace('T', ' ')?.let { Text(it, style = BrainType.meta, color = t.t3, modifier = Modifier.padding(top = 4.dp)) }
            Spacer(Modifier.height(Space.lg))
            Text(sel.summary?.summary ?: stringResource(Res.string.sec_calls_nosummary), style = BrainType.body, color = t.t1)
            sel.summary?.topics?.takeIf { it.isNotEmpty() }?.let { Text(it.joinToString(" · "), style = BrainType.meta, color = t.t3, modifier = Modifier.padding(top = 10.dp)) }
        }
        return
    }
    SectionFrame(stringResource(Res.string.sec_calls_title)) {
        LoadBox(load, loader::refresh) { items ->
            if (items.isEmpty()) EmptyText(stringResource(Res.string.sec_calls_empty))
            else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                items(items, key = { it.id }) { r ->
                    BrainListRow(
                        r.label,
                        meta = listOfNotNull(r.startedAt?.take(10)?.let { shortDate(it) }, r.summary?.summary?.take(80)).joinToString(" · "),
                        leading = { androidx.compose.material3.Icon(if (r.isOutgoing) Icons.AutoMirrored.Rounded.CallMade else Icons.AutoMirrored.Rounded.CallReceived, null, tint = BrainTheme.colors.t2) },
                        onClick = { open = r },
                    )
                }
            }
        }
    }
}

// ── Sistema ─────────────────────────────────────────────────────────────────

@Composable
fun SystemSection(backend: SectionsBackend) {
    val scope = rememberCoroutineScope()
    val loader = remember(backend) { Loader(scope) { backend.system() } }
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    SectionFrame(stringResource(Res.string.sec_system_title)) {
        LoadBox(load, loader::refresh) { s: SystemStatus ->
            val c = BrainTheme.colors
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = Space.margin, end = Space.margin, bottom = Space.xxl), verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
                s.serverVersion?.let { v -> item { Text(stringResource(Res.string.sec_system_version, v), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 6.dp)) } }
                item {
                    BrainCard {
                        Overline(stringResource(Res.string.sec_system_services))
                        if (s.servicesError != null) Text(s.servicesError!!, style = BrainType.meta, color = c.rose, modifier = Modifier.padding(top = 8.dp))
                        s.services.forEach { sv ->
                            Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                DataDot(if (sv.ok) c.aqua else c.rose)
                                Text(sv.name, style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                                sv.ms?.let { Text("${it.roundToInt()} ms", style = BrainType.mono, color = c.t3) }
                            }
                        }
                    }
                }
                if (s.sources.isNotEmpty()) item {
                    BrainCard {
                        Overline(stringResource(Res.string.sec_system_sources))
                        s.sources.forEach { src ->
                            Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                DataDot(if (src.healthy) c.aqua else if (src.configured) c.rose else c.s3)
                                Column(Modifier.weight(1f)) {
                                    Text(src.label, style = BrainType.body, color = c.t1)
                                    src.lastError?.let { Text(it, style = BrainType.meta, color = c.rose, maxLines = 2) }
                                }
                                Text("${src.docs}", style = BrainType.mono, color = c.t3)
                            }
                        }
                    }
                }
            }
        }
    }
}
