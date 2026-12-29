// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.finance.Assets
import io.github.enricof64.eri.finance.BeniAsset
import io.github.enricof64.eri.finance.BeniGroups
import io.github.enricof64.eri.finance.BeniSection
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.Liabilities
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** Beni (SPEC §922, read only): totals one per currency (never added together), the assets with their valuation state, the debts. */
@Composable
internal fun BeniScreen(session: FinanceSession) {
    LaunchedEffect(session) { session.beni.start() }
    val ui by session.beni.state.collectAsState()
    val style = rememberNumberStyle()
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        LoadBox(ui.assets, onRetry = session.beni::reload) { a: Assets -> AssetsCard(a, style) }
        (ui.liabilities as? FinanceLoad.Ready<Liabilities>)?.data?.takeIf { it.liabilities.isNotEmpty() }?.let { LiabilitiesCard(it, style) }
    }
}

@Composable
private fun categoryLabel(category: String): String = stringResource(
    when (category) {
        "real_estate" -> Res.string.beni_cat_real_estate
        "vehicle" -> Res.string.beni_cat_vehicle
        "watch" -> Res.string.beni_cat_watch
        "precious_metal" -> Res.string.beni_cat_precious_metal
        "art" -> Res.string.beni_cat_art
        "collection" -> Res.string.beni_cat_collection
        "jewellery" -> Res.string.beni_cat_jewellery
        "business" -> Res.string.beni_cat_business
        "equity_stake" -> Res.string.beni_cat_equity_stake
        else -> Res.string.beni_cat_other
    },
)

@Composable
private fun AssetsCard(a: Assets, style: NumberStyle) {
    val c = BrainTheme.colors
    val shown = a.assets.filter { it.status == "held" }
    BrainCard {
        Text(stringResource(Res.string.beni_title), style = BrainType.cardTitle, color = c.t1)
        if (shown.isEmpty()) {
            Text(stringResource(Res.string.beni_empty_title), style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = Space.sm))
            Text(stringResource(Res.string.beni_empty_body), style = BrainType.bodySmall, color = c.t2)
            return@BrainCard
        }
        Text(stringResource(Res.string.beni_total), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        a.totals.forEach { Text(FinanceFormat.money(it.value, it.currency, style), style = BrainType.bigNumber, color = c.t1) }
        BeniGroups.sections(a).forEach { sec ->
            sec.key?.let { SectionHeader(it, sec, style) }
            sec.assets.forEachIndexed { i, x -> if (i > 0) HorizontalDivider(color = c.line); AssetRow(x, style) }
        }
        BasisLine(a.basis)
    }
}

@Composable
private fun AssetRow(x: BeniAsset, style: NumberStyle) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(x.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(categoryLabel(x.category), style = BrainType.meta, color = c.t3)
            }
            // no valuation is "no valuation yet", never 0
            Text(x.value?.let { FinanceFormat.money(it, x.currency, style) } ?: stringResource(Res.string.beni_no_value), style = BrainType.body, color = c.t1, maxLines = 1)
        }
        val kind = when (x.valueKind) { "estimate" -> stringResource(Res.string.beni_estimate); "declared" -> stringResource(Res.string.beni_declared); else -> null }
        val line = listOfNotNull(kind, x.valueAsOf?.let { stringResource(Res.string.as_of, it) }, x.mySharePercent?.takeIf { it < 100.0 }?.let { stringResource(Res.string.beni_share, ChartMath.percent(it / 100.0, style)) }).joinToString(" · ")
        if (line.isNotEmpty()) Text(line, style = BrainType.meta, color = c.t3)
        if (x.stale && x.staleDays != null) Text(stringResource(Res.string.beni_stale, x.staleDays.toString()), style = BrainType.meta, color = c.amber)
        if (x.debt != null && x.equity != null) Text(stringResource(Res.string.beni_debt_equity, FinanceFormat.money(x.debt!!, x.currency, style), FinanceFormat.money(x.equity!!, x.currency, style)), style = BrainType.meta, color = c.t2)
    }
}

@Composable
private fun LiabilitiesCard(l: Liabilities, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.beni_liabilities), style = BrainType.cardTitle, color = c.t1)
        l.liabilities.forEach {
            Row(Modifier.fillMaxWidth().padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(it.name, style = BrainType.body, color = c.t1)
                    it.nextDue?.let { d -> Text(stringResource(Res.string.beni_next_due, d), style = BrainType.meta, color = c.t3) }
                }
                Text(it.principalResidual?.let { v -> FinanceFormat.money(v, it.currency, style) } ?: stringResource(Res.string.not_available), style = BrainType.body, color = c.t1, maxLines = 1)
            }
        }
        BasisLine(l.basis)
    }
}

/** The title of a section with its subtotal per currency (never added across currencies) and, when some assets have no value yet, how many. */
@Composable
private fun SectionHeader(key: String, sec: BeniSection, style: NumberStyle) {
    val c = BrainTheme.colors
    val title = stringResource(
        when (key) {
            "property" -> Res.string.beni_group_property
            "investment_property" -> Res.string.beni_group_investment_property
            "vehicles" -> Res.string.beni_group_vehicles
            "valuables" -> Res.string.beni_group_valuables
            else -> Res.string.beni_group_stakes_other
        },
    )
    Column(Modifier.fillMaxWidth().padding(top = Space.md)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(title, style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
            Text(sec.totals.joinToString("  ") { FinanceFormat.money(it.value, it.currency, style) }, style = BrainType.body, color = c.t1, maxLines = 1)
        }
        if (sec.countNoValue > 0) Text(stringResource(Res.string.beni_group_no_value, sec.countNoValue.toString()), style = BrainType.meta, color = c.t3)
    }
}
