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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.RosterUiState
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.RosterState
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** The words of a roster state, from the resources (the state itself is the server's; an unknown one is «idle»). */
@Composable
fun rosterStateText(state: RosterState): String = stringResource(when (state) {
    RosterState.Working -> Res.string.roster_state_working
    RosterState.WaitingForYou -> Res.string.roster_state_waiting
    RosterState.Idle -> Res.string.roster_state_idle
    RosterState.Paused -> Res.string.roster_state_paused
})

class RosterActions(
    val onClose: () -> Unit,
    val onRetry: () -> Unit,
    /** A row tapped: the agent's home page. */
    val onOpen: (AgentRosterEntry) -> Unit,
)

/**
 * The roster (SPEC §425): the person's agents as a list of contacts with their live state. What needs a look
 * (working, waiting for you) comes first. Read-only: settings and limits are edited on the web.
 */
@Composable
fun RosterScreen(state: RosterUiState, actions: RosterActions, modifier: Modifier = Modifier) {
    LaunchedEffect(Unit) { actions.onRetry() }
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(stringResource(Res.string.roster_title), actions.onClose, subtitle = stringResource(Res.string.roster_sub))
        when {
            state.loading && state.entries.isEmpty() -> Loading()
            state.error != null && state.entries.isEmpty() -> ErrorBox(state.error, actions.onRetry)
            state.entries.isEmpty() -> Text(stringResource(Res.string.roster_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(20.dp))
            else -> LazyColumn(
                contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(state.entries, key = { it.id }) { e -> RosterRow(e) { actions.onOpen(e) } }
            }
        }
    }
}

@Composable
private fun RosterRow(e: AgentRosterEntry, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.panel)
    val st = e.rosterState
    Row(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(androidx.compose.foundation.BorderStroke(1.dp, c.line), shape)
            .clickable(role = Role.Button, onClick = onClick).padding(14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(e.emoji?.takeIf { it.isNotBlank() } ?: e.name.trim().firstOrNull()?.uppercase() ?: "?", style = BrainType.cardTitle, color = c.t1)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(e.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                if (st == RosterState.Working && e.detail.isNotBlank()) stringResource(Res.string.roster_working_on, e.detail) else rosterStateText(st),
                style = BrainType.meta, color = if (st == RosterState.WaitingForYou) c.rose else c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            if (e.pending.total > 0) Text(stringResource(Res.string.roster_pending, e.pending.approvals, e.pending.proposals), style = BrainType.meta, color = c.t3)
        }
    }
}
