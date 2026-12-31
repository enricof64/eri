// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.ActivityUiState
import io.github.enricof64.eri.shared.agentsactivity.ActivityRow
import io.github.enricof64.eri.shared.agentsactivity.AgentsActivityRules
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.chatui.resources.*
import org.jetbrains.compose.resources.stringResource

class AgentsNowActions(
    val onClose: () -> Unit,
    val onRefresh: () -> Unit,
    /** A row tapped; the host decides where it leads (null = the row has no page of its own). */
    val onOpen: (ActivityRow) -> Unit,
    /** How often the list is read again while the tab is open. */
    val pollMs: Long = 15_000,
)

/** The words of an activity state, from the resources (an unknown one reads as idle). */
@Composable
private fun activityStateText(state: String): String = stringResource(when (state) {
    "working" -> Res.string.activity_state_working
    "waiting" -> Res.string.activity_state_waiting
    "failed" -> Res.string.activity_state_failed
    "paused" -> Res.string.activity_state_paused
    else -> Res.string.activity_state_idle
})

/**
 * «Now»: what the agents, crews, consultations, Code sessions and mail agents are doing right now. Running, waiting and
 * failed rows are listed; idle and paused agents are only counted. Read-only; it polls while it is on screen.
 */
@Composable
fun AgentsNow(state: ActivityUiState, actions: AgentsNowActions, modifier: Modifier = Modifier) {
    LaunchedEffect(Unit) {
        while (true) {
            actions.onRefresh()
            kotlinx.coroutines.delay(actions.pollMs)
        }
    }
    val c = BrainTheme.colors
    val a = state.activity
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(stringResource(Res.string.activity_title), actions.onClose, subtitle = stringResource(Res.string.activity_sub))
        if (a == null) {
            if (state.error != null) Text(state.error, style = BrainType.body, color = c.rose, modifier = Modifier.padding(20.dp)) else Loading()
            return@Column
        }
        val split = AgentsActivityRules.split(a)
        LazyColumn(
            contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (split.live.isEmpty()) item("none") {
                Text(stringResource(Res.string.activity_none), style = BrainType.body, color = c.t3, modifier = Modifier.padding(vertical = 8.dp))
            }
            items(split.live, key = { it.kind + ":" + it.id }) { r -> ActivityRowCard(r) { actions.onOpen(r) } }
            if (split.quiet > 0) item("quiet") {
                Text(stringResource(Res.string.activity_quiet, split.quiet), style = BrainType.body, color = c.t3, modifier = Modifier.padding(top = 4.dp))
            }
            if (a.degraded.isNotEmpty()) item("degraded") {
                // a source the server could not read is never «nothing happening»
                Text(stringResource(Res.string.activity_degraded, a.degraded.joinToString(", ")), style = BrainType.body, color = c.amber)
            }
            if (state.error != null) item("err") { Text(state.error, style = BrainType.body, color = c.rose) }
        }
    }
}

@Composable
private fun ActivityRowCard(r: ActivityRow, onOpen: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val fg = when (r.state) { "waiting" -> c.amber; "failed" -> c.rose; "working" -> c.aqua; else -> c.t2 }
    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).clickable(onClick = onOpen)
        .padding(horizontal = 16.dp, vertical = 14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(r.name.ifBlank { r.id }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Text(activityStateText(r.state), style = BrainType.body, color = fg)
        }
        if (r.detail.isNotBlank()) Text(r.detail, style = BrainType.body, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}
