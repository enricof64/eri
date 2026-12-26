// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.DayPlan
import io.github.enricof64.eri.tasks.data.PlanItem
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import org.jetbrains.compose.resources.stringResource

enum class PlanPhase { IDLE, THINKING, DONE, ERROR }

/** The day plan card: its phase, today's plan (kept for the day), dismissed for today, the last error code. */
data class PlanState(
    val phase: PlanPhase = PlanPhase.IDLE,
    val plan: DayPlan? = null,
    val hidden: Boolean = false,
    val error: String? = null,
)

/**
 * «Today's plan» (as Android's PlanCard): a 30 dp orb + title + ✕, a line, then «Plan the day». While ERI thinks the orb
 * thinks; then the plan (2-3 sentences) and the tasks in ERI's order (a tap opens one), with «Plan again».
 */
@Composable
fun PlanCard(
    state: PlanState,
    overdue: Int,
    today: Int,
    assistantName: String,
    onPlan: () -> Unit,
    onHide: () -> Unit,
    onOpen: (PlanItem) -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    // the orb speaks for a moment when the plan arrives, then rests
    var speaking by remember { mutableStateOf(false) }
    LaunchedEffect(state.phase) {
        if (state.phase == PlanPhase.DONE) { speaking = true; delay(2_500); speaking = false }
    }
    val mode = when {
        state.phase == PlanPhase.THINKING -> OrbMode.THINKING
        state.phase == PlanPhase.ERROR -> OrbMode.ERROR
        speaking -> OrbMode.SPEAKING
        else -> OrbMode.IDLE
    }
    BrainCard(modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp), padding = PaddingValues(horizontal = 16.dp, vertical = 14.dp)) {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                EriOrb(size = 30.dp, mode = mode, style = OrbStyle.Avatar.copy(core = 0.6f))
                Text(
                    stringResource(when (state.phase) {
                        PlanPhase.THINKING -> Res.string.plan_thinking_title
                        PlanPhase.DONE -> Res.string.plan_done_title
                        else -> Res.string.plan_title
                    }),
                    style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f),
                )
                IconButton(onClick = onHide, modifier = Modifier.size(32.dp)) {
                    Icon(Icons.Rounded.Close, stringResource(Res.string.plan_hide), tint = c.t3, modifier = Modifier.size(18.dp))
                }
            }
            val body = when (state.phase) {
                PlanPhase.IDLE -> stringResource(Res.string.plan_idle_text, overdue, today, io.github.enricof64.eri.shared.model.AssistantNames.isolate(assistantName))
                PlanPhase.THINKING -> stringResource(Res.string.plan_thinking_text)
                PlanPhase.DONE -> state.plan?.text.orEmpty()
                PlanPhase.ERROR -> stringResource(if (state.error == "network") Res.string.plan_offline else Res.string.plan_error)
            }
            Text(body, style = BrainType.bodySmall.copy(fontSize = BrainType.bodySmall.fontSize * 0.965f), color = c.t2)
            val items = state.plan?.items.orEmpty()
            if (state.phase == PlanPhase.DONE && items.isNotEmpty()) {
                Column { items.forEachIndexed { i, it -> PlanRow(i + 1, it, onOpen) } }
            }
            when (state.phase) {
                PlanPhase.IDLE -> BrainButton(stringResource(Res.string.plan_make), onClick = onPlan, icon = Icons.Rounded.AutoAwesome, height = 34.dp)
                PlanPhase.ERROR -> BrainButton(stringResource(Res.string.plan_retry), onClick = onPlan, filled = false, icon = Icons.Rounded.Refresh, height = 34.dp)
                PlanPhase.DONE -> BrainButton(stringResource(Res.string.plan_again), onClick = onPlan, filled = false, icon = Icons.Rounded.Refresh, height = 34.dp)
                PlanPhase.THINKING -> Unit
            }
        }
    }
}

@Composable
private fun PlanRow(n: Int, item: PlanItem, onOpen: (PlanItem) -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable { onOpen(item) }.padding(vertical = 6.dp),
        verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(n.toString(), style = BrainType.mono, color = c.t3, modifier = Modifier.width(16.dp).padding(top = 2.dp))
        Column(Modifier.weight(1f)) {
            Text(item.title, style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val meta = listOfNotNull(item.at, item.note.takeIf { it.isNotBlank() },
                if (item.overdueDays > 0) stringResource(Res.string.late_days, item.overdueDays) else null)
            if (meta.isNotEmpty()) Text(
                meta.joinToString(" · "), style = BrainType.mono.copy(fontSize = BrainType.mono.fontSize * 0.96f),
                color = if (item.overdueDays > 0 && item.at == null && item.note.isBlank()) c.rose else c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
