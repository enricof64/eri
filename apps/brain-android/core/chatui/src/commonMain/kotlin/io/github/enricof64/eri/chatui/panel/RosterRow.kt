package io.github.enricof64.eri.chatui.panel

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.panel_roster_open_board
import io.github.enricof64.eri.chatui.resources.panel_roster_open_home
import io.github.enricof64.eri.chatui.resources.proposals_entry_count
import io.github.enricof64.eri.chatui.resources.panel_roster_pending
import io.github.enricof64.eri.chatui.resources.panel_roster_limits_web
import io.github.enricof64.eri.chatui.resources.panel_roster_state_idle
import io.github.enricof64.eri.chatui.resources.panel_roster_state_paused
import io.github.enricof64.eri.chatui.resources.panel_roster_state_waiting
import io.github.enricof64.eri.chatui.resources.panel_roster_state_working
import io.github.enricof64.eri.chatui.resources.panel_roster_usage_blocked
import io.github.enricof64.eri.chatui.resources.panel_roster_usage_runs
import io.github.enricof64.eri.chatui.resources.panel_roster_usage_warn
import io.github.enricof64.eri.chatui.resources.panel_roster_working_on
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.RosterState
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * One agent of the roster (SPEC §425): its live state (working on X, waiting for you, idle, paused), what waits for
 * the person, the usage against its caps (read-only: limits are set on the web) and a way into its home chat.
 * The state and the numbers are the server's; this only draws them.
 */
@Composable
internal fun RosterRow(e: AgentRosterEntry, ctx: PanelContext, onProposals: (() -> Unit)? = null) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(18.dp)
    val scope = rememberCoroutineScope()
    val uri = LocalUriHandler.current
    val state = e.rosterState
    val stateText = stringResource(when (state) {
        RosterState.Working -> Res.string.panel_roster_state_working
        RosterState.WaitingForYou -> Res.string.panel_roster_state_waiting
        RosterState.Idle -> Res.string.panel_roster_state_idle
        RosterState.Paused -> Res.string.panel_roster_state_paused
    })
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            PanelBadge(e.emoji?.takeIf { it.isNotBlank() } ?: e.name.trim().firstOrNull()?.uppercase() ?: "?", e.color, 40)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(e.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(stateText, style = BrainType.meta, color = if (state == RosterState.WaitingForYou) c.rose else c.t2)
            }
        }
        if (state == RosterState.Working && e.detail.isNotBlank()) {
            Text(stringResource(Res.string.panel_roster_working_on, e.detail), style = BrainType.meta, color = c.t2)
        }
        if (e.pending.total > 0) {
            Text(stringResource(Res.string.panel_roster_pending, e.pending.approvals, e.pending.proposals), style = BrainType.meta, color = c.t2)
        }
        e.usage.capRuns?.let { cap ->
            Text(stringResource(Res.string.panel_roster_usage_runs, e.usage.runsToday, cap), style = BrainType.meta, color = c.t3)
        }
        if (e.usage.blocked) Text(stringResource(Res.string.panel_roster_usage_blocked), style = BrainType.meta, color = c.rose)
        else if (e.usage.warn) Text(stringResource(Res.string.panel_roster_usage_warn), style = BrainType.meta, color = c.t2)
        if (e.usage.capRuns != null || e.usage.capTokens != null) {
            Text(stringResource(Res.string.panel_roster_limits_web), style = BrainType.meta, color = c.t3)
        }
        BrainButton(
            stringResource(Res.string.panel_roster_open_home),
            onClick = {
                scope.launch {
                    val cid = e.homeConversation ?: runCatching { ctx.backend.openHome(e.id) }.getOrNull()
                    if (cid != null) ctx.controller.open(cid)
                }
            },
            filled = false, icon = Icons.Rounded.Home, height = 40.dp,
        )
        // SPEC §434: this agent's board on the web, only when the server sent its link (hand-off record on, work space)
        e.boardLink?.let { link ->
            BrainButton(stringResource(Res.string.panel_roster_open_board), onClick = { runCatching { uri.openUri(link) } }, filled = false, height = 40.dp)
        }
        // SPEC §423: this agent's proposals, only when the inbox is on (the caller passes null otherwise)
        onProposals?.let { open ->
            BrainButton(stringResource(Res.string.proposals_entry_count, e.pending.proposals), onClick = open, filled = false, height = 40.dp)
        }
    }
}

/** The roster, or nothing when the server has it off or cannot be reached: the Agents page is then exactly as before. */
internal suspend fun PanelBackend.rosterOrEmpty(): List<AgentRosterEntry> =
    try {
        roster().orEmpty()
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        emptyList()
    }
