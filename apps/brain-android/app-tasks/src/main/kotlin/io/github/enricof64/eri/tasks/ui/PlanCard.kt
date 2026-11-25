package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.screens.PlanPhase
import io.github.enricof64.eri.tasks.screens.PlanState
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.data.PlanItem
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay

/**
 * «Piano di oggi» (redesign v1, SPEC §44): a 30 dp orb + title + ✕, a line,
 * then «Pianifica la giornata». While ERI thinks the orb thinks; then the
 * plan (2–3 sentences) and the tasks in ERI's order — a tap opens one —,
 * with «Rifai» to ask again. Hidden with ✕ until tomorrow.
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
    BrainCard(modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
        padding = androidx.compose.foundation.layout.PaddingValues(horizontal = 16.dp, vertical = 14.dp)) {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                EriOrb(size = 30.dp, mode = mode, style = OrbStyle.Avatar.copy(core = 0.6f))
                Text(stringResource(when (state.phase) {
                    PlanPhase.THINKING -> R.string.plan_thinking_title
                    PlanPhase.DONE -> R.string.plan_done_title
                    else -> R.string.plan_title
                }), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
                IconButton(onClick = onHide, modifier = Modifier.size(32.dp)) {
                    Icon(Icons.Rounded.Close, stringResource(R.string.plan_hide), tint = c.t3, modifier = Modifier.size(18.dp))
                }
            }
            val body = when (state.phase) {
                PlanPhase.IDLE -> stringResource(R.string.plan_idle_text, overdue, today, assistantName)
                PlanPhase.THINKING -> stringResource(R.string.plan_thinking_text)
                PlanPhase.DONE -> state.plan?.text.orEmpty()
                PlanPhase.ERROR -> stringResource(if (state.error == "network") R.string.plan_offline else R.string.plan_error)
            }
            Text(body, style = BrainType.bodySmall.copy(fontSize = BrainType.bodySmall.fontSize * 0.965f), color = c.t2)
            val items = state.plan?.items.orEmpty()
            if (state.phase == PlanPhase.DONE && items.isNotEmpty()) {
                Column {
                    items.forEachIndexed { i, it -> PlanRow(i + 1, it, onOpen) }
                }
            }
            when (state.phase) {
                PlanPhase.IDLE -> BrainButton(stringResource(R.string.plan_make), onClick = onPlan, icon = Icons.Rounded.AutoAwesome, height = 34.dp)
                PlanPhase.ERROR -> BrainButton(stringResource(R.string.plan_retry), onClick = onPlan, filled = false, icon = Icons.Rounded.Refresh, height = 34.dp)
                PlanPhase.DONE -> BrainButton(stringResource(R.string.plan_again), onClick = onPlan, filled = false, icon = Icons.Rounded.Refresh, height = 34.dp)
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
                if (item.overdueDays > 0) stringResource(R.string.late_days, item.overdueDays) else null)
            if (meta.isNotEmpty()) Text(meta.joinToString(" · "), style = BrainType.mono.copy(fontSize = BrainType.mono.fontSize * 0.96f),
                color = if (item.overdueDays > 0 && item.at == null && item.note.isBlank()) c.rose else c.t3, maxLines = 1,
                overflow = TextOverflow.Ellipsis)
        }
    }
}
