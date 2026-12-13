// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountBalance
import androidx.compose.material.icons.rounded.Group
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.ChipRow
import io.github.enricof64.eri.brainshell.sections.Pill
import io.github.enricof64.eri.brainshell.sections.SectionCard
import io.github.enricof64.eri.finance.Household
import io.github.enricof64.eri.finance.HouseholdController
import io.github.enricof64.eri.finance.HouseholdJoint
import io.github.enricof64.eri.finance.HouseholdMember
import io.github.enricof64.eri.finance.HouseholdUi
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.MemberKind
import io.github.enricof64.eri.finance.headlineTotals
import io.github.enricof64.eri.finance.isStale
import io.github.enricof64.eri.finance.kind
import io.github.enricof64.eri.finance.myFiguresWaiting
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/**
 * «Household» (SPEC §923), the same screen as the web (§918) on the same read: the person's own sharing switch first, then the shared
 * totals with their basis, the people (Not shared / Waiting for figures / their net total and how old it is) and the joint accounts.
 * Only totals ever reach this screen: the `Household` model has no field for another adult's accounts, movements or categories.
 */
@Composable
internal fun FinanceHouseholdScreen(controller: HouseholdController, onAsk: (String) -> Unit, modifier: Modifier = Modifier) {
    LaunchedEffect(controller) { controller.start() }
    val ui by controller.state.collectAsState()
    Column(
        modifier.verticalScroll(rememberScrollState()).padding(horizontal = Space.margin),
        verticalArrangement = Arrangement.spacedBy(Space.cardGap),
    ) {
        FinanceLoadBox(ui.household, onRetry = controller::reload) { h -> HouseholdContent(h, ui, controller, onAsk) }
        Spacer(Modifier.height(Space.xxl * 2))
    }
}

@Composable
private fun HouseholdContent(h: Household, ui: HouseholdUi, controller: HouseholdController, onAsk: (String) -> Unit) {
    val currency = h.meta.currency
    val offline = (ui.household as? FinanceLoad.Ready)?.offline != null
    ShareCard(h, ui, offline, controller::setSharing)
    TotalsCard(h, currency)
    MembersCard(h, currency)
    if (h.joint.isNotEmpty()) JointCard(h.joint, currency)
    Text(stringResource(Res.string.fin_hh_privacy), style = BrainType.meta, color = BrainTheme.colors.t3)
    HouseholdAdvisorCard(onAsk)
}

/** The switch comes first: what is shared (totals only), what never is, and the one write of this screen. */
@Composable
private fun ShareCard(h: Household, ui: HouseholdUi, offline: Boolean, onSet: (Boolean) -> Unit) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_hh_share_title), Icons.Rounded.Lock, c.aqua) {
        Text(stringResource(Res.string.fin_hh_share_body), style = BrainType.bodySmall, color = c.t2)
        Spacer(Modifier.height(Space.sm))
        Row(Modifier.fillMaxWidth().semantics(mergeDescendants = true) {}, verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.fin_hh_share_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            // never optimistic and never from the offline copy: the switch moves only with the server's answer
            BrainSwitch(h.mySharing, onSet, enabled = !ui.saving && !offline)
        }
        if (offline) Text(stringResource(Res.string.fin_hh_share_offline), style = BrainType.meta, color = c.amber)
        if (ui.saveFailed) Text(stringResource(Res.string.fin_hh_share_failed), style = BrainType.meta, color = c.rose)
        if (h.myFiguresWaiting()) Text(stringResource(Res.string.fin_hh_waiting), style = BrainType.meta, color = c.t3)
    }
}

/** The totals of what is shared, each with its basis; with nobody sharing a sentence, never a zero. */
@Composable
private fun TotalsCard(h: Household, currency: String) {
    val c = BrainTheme.colors
    val lines = h.headlineTotals()
    SectionCard(stringResource(Res.string.fin_hh_total), Icons.Rounded.AccountBalance, c.aqua) {
        if (lines.isEmpty()) {
            Text(stringResource(Res.string.fin_hh_none), style = BrainType.bodySmall, color = c.t2)
            return@SectionCard
        }
        Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            lines.forEach { l ->
                Row(Modifier.fillMaxWidth().semantics(mergeDescendants = true) {}, verticalAlignment = Alignment.CenterVertically) {
                    Text(viewLabel(l.view), style = BrainType.body, color = c.t2, modifier = Modifier.weight(1f))
                    Text(FinanceFmt.money(l.value, currency), style = BrainType.cardTitle, color = c.t1)
                }
            }
            BasisLine(lines.first().basis)
        }
    }
}

@Composable
private fun MembersCard(h: Household, currency: String) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_hh_members), Icons.Rounded.Group, c.lilac) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.md)) {
            h.members.forEach { m -> MemberRow(m, currency) }
        }
    }
}

@Composable
private fun MemberRow(m: HouseholdMember, currency: String) {
    val c = BrainTheme.colors
    val you = if (m.isMe) " (" + stringResource(Res.string.fin_hh_you) + ")" else ""
    Row(Modifier.fillMaxWidth().semantics(mergeDescendants = true) {}, verticalAlignment = Alignment.CenterVertically) {
        InitialsCircle(m.person)
        Spacer(Modifier.width(Space.md))
        Column(Modifier.weight(1f)) {
            Text(m.person + you, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (m.kind() == MemberKind.FIGURES && m.isStale()) {
                val days = m.staleDays ?: 0
                Pill(pluralStringResource(Res.plurals.fin_hh_stale, days, days), color = c.amber)
            }
        }
        when (m.kind()) {
            MemberKind.NOT_SHARED -> Pill(stringResource(Res.string.fin_hh_notshared), color = c.t3)
            MemberKind.WAITING -> Text(stringResource(Res.string.fin_hh_pending), style = BrainType.meta, color = c.t3)
            MemberKind.FIGURES -> Column(horizontalAlignment = Alignment.End) {
                Text(FinanceFmt.money(m.net ?: 0.0, currency), style = BrainType.body, color = c.t1)
                Text(listOfNotNull(viewShort("net"), m.asOf?.takeIf { it.isNotBlank() }).joinToString(" · "), style = BrainType.meta, color = c.t3)
            }
        }
    }
}

/** Joint accounts are listed once; whether one is counted is the server's word (every holder in the household must share). */
@Composable
private fun JointCard(joint: List<HouseholdJoint>, currency: String) {
    val c = BrainTheme.colors
    SectionCard(stringResource(Res.string.fin_hh_joint), Icons.Rounded.AccountBalance, c.amber) {
        Column(verticalArrangement = Arrangement.spacedBy(Space.md)) {
            joint.forEach { j ->
                Row(Modifier.fillMaxWidth().semantics(mergeDescendants = true) {}, verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(j.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(j.holders.joinToString(", "), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    Column(horizontalAlignment = Alignment.End) {
                        Text(FinanceFmt.money(j.value, currency), style = BrainType.body, color = c.t1)
                        Pill(
                            stringResource(if (j.counted) Res.string.fin_hh_counted else Res.string.fin_hh_notcounted),
                            color = if (j.counted) c.aqua else c.t3,
                        )
                    }
                }
            }
        }
    }
}

/** The advisor, as on Today: the question names this screen, so «explain this» needs nothing typed (no amounts and no names in it). */
@Composable
private fun HouseholdAdvisorCard(onAsk: (String) -> Unit) {
    val c = BrainTheme.colors
    val labels = listOf(stringResource(Res.string.fin_ask_hh_label), stringResource(Res.string.fin_ask_hh_joint_label))
    val texts = listOf(stringResource(Res.string.fin_ask_hh_text), stringResource(Res.string.fin_ask_hh_joint_text))
    BrainCard(onClick = { onAsk(texts[0]) }) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            EriOrb(size = 44.dp, animate = false)
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.fin_advisor_title), style = BrainType.cardTitle, color = c.t1)
                Text(stringResource(Res.string.fin_advisor_open), style = BrainType.meta, color = c.t2)
            }
        }
        Spacer(Modifier.height(Space.md))
        ChipRow(listOf(0, 1), null, { labels[it] }, { it?.let { i -> onAsk(texts[i]) } }, allLabel = null, gutter = 0.dp)
    }
}
