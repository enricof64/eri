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
