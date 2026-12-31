// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.proposals

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_retry
import io.github.enricof64.eri.chatui.resources.proposals_age_d
import io.github.enricof64.eri.chatui.resources.proposals_age_h
import io.github.enricof64.eri.chatui.resources.proposals_age_m
import io.github.enricof64.eri.chatui.resources.proposals_approve
import io.github.enricof64.eri.chatui.resources.proposals_empty
import io.github.enricof64.eri.chatui.resources.proposals_err_decided
import io.github.enricof64.eri.chatui.resources.proposals_err_gone
import io.github.enricof64.eri.chatui.resources.proposals_err_no_lock
import io.github.enricof64.eri.chatui.resources.proposals_err_not_unlocked
import io.github.enricof64.eri.chatui.resources.proposals_err_offline
import io.github.enricof64.eri.chatui.resources.proposals_err_other
import io.github.enricof64.eri.chatui.resources.proposals_err_owner
import io.github.enricof64.eri.chatui.resources.proposals_frozen
import io.github.enricof64.eri.chatui.resources.proposals_group_count
import io.github.enricof64.eri.chatui.resources.proposals_load_failed
import io.github.enricof64.eri.chatui.resources.proposals_only_agent
import io.github.enricof64.eri.chatui.resources.proposals_reject
import io.github.enricof64.eri.chatui.resources.proposals_show_all
import io.github.enricof64.eri.chatui.resources.proposals_status_approved
import io.github.enricof64.eri.chatui.resources.proposals_status_executed
import io.github.enricof64.eri.chatui.resources.proposals_status_failed
import io.github.enricof64.eri.chatui.resources.proposals_status_open
import io.github.enricof64.eri.chatui.resources.proposals_status_rejected
import io.github.enricof64.eri.shared.history.AgentProposal
import io.github.enricof64.eri.shared.history.ProposalFailure
import io.github.enricof64.eri.shared.history.ProposalRules
import io.github.enricof64.eri.shared.history.ProposalState
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlin.time.Clock
import org.jetbrains.compose.resources.stringResource

/**
 * The body of the proposals screen (SPEC §423): the proposals waiting for the person, grouped by agent, each with the call
 * the agent froze written out in full, then Approve / Reject. [agentId] narrows it to one agent ([onShowAll] clears that).
 * The page header is the host's (the iOS panel's, the Android page bar). A state this build does not know is shown as «open»
 * and has no buttons.
 */
@Composable
fun ProposalsList(model: ProposalsModel, agentId: String?, onShowAll: (() -> Unit)?, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val s = model.state.collectAsState().value
    LaunchedEffect(model) { model.refresh() }
    val groups = ProposalRules.group(s.rows, agentId)
    Box(modifier.fillMaxSize().background(c.bg)) {
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp, top = 4.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (s.loadFailed) item("failed") {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(stringResource(if (s.offline) Res.string.proposals_err_offline else Res.string.proposals_load_failed),
                        style = BrainType.bodySmall, color = c.rose, modifier = Modifier.weight(1f))
                    BrainButton(stringResource(Res.string.chat_retry), onClick = model::refresh, filled = false, height = 36.dp)
                }
            }
            s.notice?.let { n -> item("notice") { Text(failureText(n, 0), style = BrainType.bodySmall, color = c.rose) } }
            if (agentId != null && onShowAll != null) item("filter") {
                val name = groups.firstOrNull()?.name ?: s.rows.firstOrNull { it.agentId == agentId }?.agentName.orEmpty()
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(stringResource(Res.string.proposals_only_agent, name), style = BrainType.meta, color = c.t2, modifier = Modifier.weight(1f))
                    Text(stringResource(Res.string.proposals_show_all), style = BrainType.meta, color = c.t1,
                        modifier = Modifier.clickable(onClick = onShowAll).padding(vertical = 6.dp))
                }
            }
            if (s.loaded && groups.isEmpty() && !s.loadFailed) item("empty") {
                Text(stringResource(Res.string.proposals_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(vertical = 24.dp))
            }
            groups.forEach { g ->
                item("h-" + g.agentId) {
                    Overline(g.name + " · " + stringResource(Res.string.proposals_group_count, ProposalRules.pending(g.rows)), Modifier.padding(top = 10.dp, bottom = 2.dp))
                }
                items(g.rows, key = { it.id }) { p -> ProposalCard(p, s.busy, s.failures[p.id], s.otherStatus[p.id] ?: 0, model) }
            }
        }
    }
}

@Composable
private fun ProposalCard(p: AgentProposal, busy: Set<String>, failure: ProposalFailure?, otherStatus: Int, model: ProposalsModel) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.panel)
    val sending = p.id in busy
    val (unit, n) = ProposalRules.age(ProposalRules.ageSeconds(p, Clock.System.now().epochSeconds))
    val age = stringResource(when (unit) { 'm' -> Res.string.proposals_age_m; 'h' -> Res.string.proposals_age_h; else -> Res.string.proposals_age_d }, n)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(p.label.ifBlank { p.tool }, style = BrainType.cardTitle, color = c.t1, maxLines = 3, overflow = TextOverflow.Ellipsis)
        Text(age, style = BrainType.meta, color = c.t3)
        val lines = ProposalRules.lines(p.params)
        if (lines.isNotEmpty()) {
            Overline(stringResource(Res.string.proposals_frozen))
            lines.forEach { l ->
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(l.name, style = BrainType.meta, color = c.t3, modifier = Modifier.weight(0.34f))
                    Text(l.value, style = BrainType.meta, color = c.t1, modifier = Modifier.weight(0.66f))
                }
            }
        }
        if (p.canDecide) {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                BrainButton(stringResource(Res.string.proposals_approve), onClick = { model.decide(p.id, true) }, icon = Icons.Rounded.Check, height = 40.dp, enabled = !sending)
                BrainButton(stringResource(Res.string.proposals_reject), onClick = { model.decide(p.id, false) }, filled = false, icon = Icons.Rounded.Close, height = 40.dp, enabled = !sending)
            }
        } else {
            Text(stringResource(when (p.state) {
                ProposalState.Approved -> Res.string.proposals_status_approved
                ProposalState.Rejected -> Res.string.proposals_status_rejected
                ProposalState.Executed -> Res.string.proposals_status_executed
                ProposalState.Failed -> Res.string.proposals_status_failed
                else -> Res.string.proposals_status_open
            }), style = BrainType.meta, color = if (p.state == ProposalState.Failed) c.rose else c.t2)
        }
        failure?.let { f -> Text(failureText(f, otherStatus), style = BrainType.bodySmall, color = c.rose) }
    }
}

/** A failed decision in words (never the server's English); [status] only for [ProposalFailure.Other]. */
@Composable
private fun failureText(f: ProposalFailure, status: Int): String = when (f) {
    ProposalFailure.AlreadyDecided -> stringResource(Res.string.proposals_err_decided)
    ProposalFailure.OnlyOwner -> stringResource(Res.string.proposals_err_owner)
    ProposalFailure.Gone -> stringResource(Res.string.proposals_err_gone)
    ProposalFailure.Offline -> stringResource(Res.string.proposals_err_offline)
    ProposalFailure.NotUnlocked -> stringResource(Res.string.proposals_err_not_unlocked)
    ProposalFailure.NoLock -> stringResource(Res.string.proposals_err_no_lock)
    ProposalFailure.Other -> stringResource(Res.string.proposals_err_other, status)
}
