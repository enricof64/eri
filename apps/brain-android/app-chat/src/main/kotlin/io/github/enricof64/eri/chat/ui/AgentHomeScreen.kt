package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.chatui.resources.proposals_entry_count
import android.text.format.DateUtils
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.background
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.RosterState
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

class AgentHomeActions(
    val onBack: () -> Unit,
    /** The agent's home chat (created and pinned on the server when missing). */
    val onOpenHome: (AgentRosterEntry) -> Unit,
    /** The web page where limits and the alarm clock are edited; null = the address is not known (no button). */
    val onEditOnWeb: (() -> Unit)?,
    /** SPEC §423: this agent's proposals (the inbox narrowed to it); null = the server has the inbox off. */
    val onProposals: ((AgentRosterEntry) -> Unit)? = null,
)

private fun whenText(epochSeconds: Double?): String? =
    epochSeconds?.let { DateUtils.getRelativeTimeSpanString((it * 1000).toLong(), System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString() }

/**
 * One agent's home page (SPEC §425): its live state, what waits for the person, the last and next run, the usage
 * against its limits and the way into its home chat. Read-only: limits and the alarm clock are edited on the web.
 */
@Composable
fun AgentHomeScreen(e: AgentRosterEntry, actions: AgentHomeActions, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val st = e.rosterState
    val uri = LocalUriHandler.current
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(e.name, actions.onBack, subtitle = rosterStateText(st))
        Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (st == RosterState.Working && e.detail.isNotBlank()) {
                Text(stringResource(Res.string.roster_working_on, e.detail), style = BrainType.body, color = c.t1)
            }
            if (e.pending.total > 0) Text(stringResource(Res.string.roster_pending, e.pending.approvals, e.pending.proposals), style = BrainType.body, color = c.rose)
            e.lastRun?.let { r -> Text(stringResource(Res.string.roster_last_run, r.status, whenText(r.at) ?: ""), style = BrainType.bodySmall, color = c.t2) }
            e.lastError?.let { Text(stringResource(Res.string.roster_last_error, it), style = BrainType.bodySmall, color = c.rose) }
            whenText(e.nextRun)?.let { Text(stringResource(Res.string.roster_next_run, it), style = BrainType.bodySmall, color = c.t2) }
            val u = e.usage
            u.capRuns?.let { Text(stringResource(Res.string.roster_usage_runs, u.runsToday, it), style = BrainType.bodySmall, color = c.t2) }
            u.capTokens?.let { Text(stringResource(Res.string.roster_usage_tokens, u.monthTokens, it), style = BrainType.bodySmall, color = c.t2) }
            if (u.blocked) Text(stringResource(Res.string.roster_usage_blocked), style = BrainType.bodySmall, color = c.rose)
            else if (u.warn) Text(stringResource(Res.string.roster_usage_warn), style = BrainType.bodySmall, color = c.t2)
            Text(stringResource(Res.string.roster_limits_web), style = BrainType.meta, color = c.t3, modifier = Modifier.fillMaxWidth())
            actions.onProposals?.takeIf { e.pending.proposals > 0 }?.let { go ->
                BrainButton(org.jetbrains.compose.resources.stringResource(io.github.enricof64.eri.chatui.resources.Res.string.proposals_entry_count, e.pending.proposals),
                    onClick = { go(e) }, height = 44.dp)
            }
            BrainButton(stringResource(Res.string.roster_open_home), onClick = { actions.onOpenHome(e) }, icon = Icons.Rounded.Home, height = 44.dp)
            // SPEC §434: this agent's board on the web (the server's link, only with the hand-off record on)
            e.boardLink?.let { link ->
                BrainButton(stringResource(Res.string.roster_open_board), onClick = { runCatching { uri.openUri(link) } }, filled = false, icon = Icons.Rounded.OpenInBrowser, height = 44.dp)
            }
            actions.onEditOnWeb?.let { BrainButton(stringResource(Res.string.roster_edit_web), onClick = it, filled = false, icon = Icons.Rounded.OpenInBrowser, height = 44.dp) }
        }
    }
}
