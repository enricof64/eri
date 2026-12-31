// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.Household
import io.github.enricof64.eri.finance.HouseholdMember
import io.github.enricof64.eri.finance.MemberKind
import io.github.enricof64.eri.finance.headlineTotals
import io.github.enricof64.eri.finance.isStale
import io.github.enricof64.eri.finance.kind
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The family view (SPEC §917, §923): per-person TOTALS and joint accounts, nothing else. The models have no field for another adult's
 * accounts, movements, categories or merchants, so this screen cannot draw them; it also never shows a zero for a person who did not share.
 */
@Composable
internal fun FamilyScreen(session: FinanceSession) {
    LaunchedEffect(session) { session.household.start() }
    val ui by session.household.state.collectAsState()
    val style = rememberNumberStyle()
    LoadBox(ui.household, onRetry = session.household::reload) { h: Household ->
        val c = BrainTheme.colors
        val cur = h.meta.currency
        BrainCard {
            val totals = h.headlineTotals()
            if (totals.isEmpty()) {
                Text(stringResource(Res.string.family_nobody), style = BrainType.bodySmall, color = c.t2)
            } else {
                totals.forEach { t ->
                    Text(viewLabel(t.view), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
                    Text(FinanceFormat.money(t.value, cur, style), style = if (t.view == "net") BrainType.amountHero else BrainType.cardTitle, color = c.t1)
                    if (t.view == "net") BasisLine(t.basis)
                }
            }
        }
        BrainCard {
            Text(stringResource(Res.string.family_people), style = BrainType.cardTitle, color = c.t1)
            h.members.forEachIndexed { i, m ->
                if (i > 0) HorizontalDivider(color = c.line)
                MemberRow(m, cur, style)
            }
        }
        if (h.joint.isNotEmpty()) BrainCard {
            Text(stringResource(Res.string.family_joint), style = BrainType.cardTitle, color = c.t1)
            h.joint.forEachIndexed { i, j ->
                if (i > 0) HorizontalDivider(color = c.line)
                Row(Modifier.fillMaxWidth().padding(vertical = Space.md), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(j.name, style = BrainType.body, color = c.t1)
                        Text(
                            stringResource(if (j.counted) Res.string.family_joint_counted else Res.string.family_joint_not_counted),
                            style = BrainType.meta, color = c.t3,
                        )
                    }
                    Text(FinanceFormat.money(j.value, cur, style), style = BrainType.amount, color = c.t1)
                }
            }
        }
        BrainCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.md)) {
                Text(stringResource(Res.string.family_share), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                // never optimistic: it follows the answer of the server, and an offline copy cannot be written over
                Switch(
                    checked = h.mySharing, onCheckedChange = session.household::setSharing,
                    enabled = !ui.saving && (ui.household as? FinanceLoad.Ready)?.offline == null,
                )
            }
            Text(stringResource(Res.string.family_share_hint), style = BrainType.meta, color = c.t3)
            if (ui.saveFailed) Text(stringResource(Res.string.family_share_failed), style = BrainType.meta, color = c.amber, modifier = Modifier.padding(top = Space.xs))
        }
    }
}

@Composable
private fun MemberRow(m: HouseholdMember, currency: String, style: NumberStyle) {
    val c = BrainTheme.colors
    val name = if (m.isMe) stringResource(Res.string.family_you, m.person) else m.person
    Row(Modifier.fillMaxWidth().padding(vertical = Space.md), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(name, style = BrainType.body, color = c.t1)
            if (m.kind() == MemberKind.FIGURES && m.isStale()) Text(stringResource(Res.string.family_stale, m.staleDays ?: 0), style = BrainType.meta, color = c.amber)
        }
        when (m.kind()) {
            MemberKind.NOT_SHARED -> Text(stringResource(Res.string.family_not_shared), style = BrainType.meta, color = c.t3)
            MemberKind.WAITING -> Text(stringResource(Res.string.family_waiting), style = BrainType.meta, color = c.t3)
            MemberKind.FIGURES -> Text(FinanceFormat.money(m.net ?: 0.0, currency, style), style = BrainType.amount, color = c.t1)
        }
    }
}
