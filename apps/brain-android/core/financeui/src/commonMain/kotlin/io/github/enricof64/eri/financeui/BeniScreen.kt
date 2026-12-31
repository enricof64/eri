// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.finance.AssetValuation
import io.github.enricof64.eri.finance.AssetValuations
import io.github.enricof64.eri.finance.Assets
import io.github.enricof64.eri.finance.BeniAsset
import io.github.enricof64.eri.finance.BeniEntity
import io.github.enricof64.eri.finance.BeniLiability
import io.github.enricof64.eri.finance.BeniSheet
import io.github.enricof64.eri.finance.BeniView
import io.github.enricof64.eri.finance.Entities
import io.github.enricof64.eri.finance.BeniGroups
import io.github.enricof64.eri.finance.BeniSection
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.Liabilities
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainBackButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/**
 * Beni (SPEC §922, read only): totals one per currency (never added together), the assets with their valuation state, the debts and the
 * companies. A tap opens the detail of an asset (its valuations over time, purchase, linked debts, company stake) or of a debt (its terms).
 * The one write is a declared value: typed, reviewed in a dialog with the server's own sentence, then confirmed (BeniSheet.kt).
 */
@Composable
internal fun BeniScreen(session: FinanceSession, backHandler: @Composable (enabled: Boolean, onBack: () -> Unit) -> Unit = { _, _ -> }) {
    LaunchedEffect(session) { session.beni.start() }
    val ui by session.beni.state.collectAsState()
    val style = rememberNumberStyle()
    val assets = (ui.assets as? FinanceLoad.Ready<Assets>)?.data?.assets.orEmpty()
    val debts = (ui.liabilities as? FinanceLoad.Ready<Liabilities>)?.data?.liabilities.orEmpty()
    val asset = ui.openAsset?.let { id -> assets.firstOrNull { it.id == id } }
    val debt = ui.openLiability?.let { id -> debts.firstOrNull { it.id == id } }
    // System Back leaves an asset or a debt for the list (one level), like the on-screen arrow
    backHandler(asset != null || debt != null) { session.beni.close() }
    Column(verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        when {
            asset != null -> {
                BackButton(session.beni::close)
                AssetDetailCard(asset, debts, style, onOpenDebt = session.beni::openLiability)
                SheetFacts(asset, style)
                UseCard(asset, style)
                if (BeniSheet.hasReturn(asset)) ReturnCard(ui.ret, style)
                if (BeniSheet.isLet(asset)) ProfitCard(ui.profit, style)
                ValuationsCard(ui.valuations, onRetry = session.beni::reload, style)
                if (asset.stake == null) AddValueCard(asset, ui, onSubmit = session.beni::submitValue, onConfirm = session.beni::confirmValue, onCancel = session.beni::cancelValue, onDismiss = session.beni::dismissMessage, style = style)
            }
            debt != null -> {
                BackButton(session.beni::close)
                LiabilityDetailCard(debt, assets, style, onOpenAsset = session.beni::openAsset)
            }
            else -> {
                LoadBox(ui.assets, onRetry = session.beni::reload) { a: Assets -> AssetsCard(a, style, onOpen = session.beni::openAsset) }
                (ui.liabilities as? FinanceLoad.Ready<Liabilities>)?.data?.takeIf { it.liabilities.isNotEmpty() }?.let { LiabilitiesCard(it, style, onOpen = session.beni::openLiability) }
                (ui.entities as? FinanceLoad.Ready<Entities>)?.data?.takeIf { it.entities.isNotEmpty() }?.let { EntitiesCard(it, style) }
            }
        }
    }
}

@Composable
private fun BackButton(onClick: () -> Unit) {
    BrainBackButton(onClick, stringResource(Res.string.back))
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
private fun AssetsCard(a: Assets, style: NumberStyle, onOpen: (String) -> Unit) {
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
        a.totals.forEach { Text(FinanceFormat.money(it.value, it.currency, style), style = BrainType.amountHero, color = c.t1) }
        BeniGroups.sections(a).forEach { sec ->
            sec.key?.let { SectionHeader(it, sec, style) }
            sec.assets.forEachIndexed { i, x -> if (i > 0) HorizontalDivider(color = c.line); AssetRow(x, style, onOpen) }
        }
        BasisLine(a.basis)
    }
}

@Composable
private fun AssetRow(x: BeniAsset, style: NumberStyle, onOpen: (String) -> Unit) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    Column(Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(role = Role.Button) { onOpen(x.id) }.padding(vertical = Space.sm), verticalArrangement = Arrangement.Center) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(x.name, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(categoryLabel(x.category), style = BrainType.meta, color = c.t3)
            }
            // no valuation is "no valuation yet", never 0
            Text(x.value?.let { FinanceFormat.money(it, x.currency, style) } ?: stringResource(Res.string.beni_no_value), style = BrainType.amount, color = c.t1, maxLines = 1)
        }
        val kind = when (x.valueKind) { "estimate" -> stringResource(Res.string.beni_estimate); "declared" -> stringResource(Res.string.beni_declared); else -> null }
        val line = listOfNotNull(kind, x.valueAsOf?.let { stringResource(Res.string.as_of, date(it)) }, x.mySharePercent?.takeIf { it < 100.0 }?.let { stringResource(Res.string.beni_share, ChartMath.percent(it / 100.0, style)) }).joinToString(" · ")
        if (line.isNotEmpty()) Text(line, style = BrainType.meta, color = c.t3)
        if (x.stale && x.staleDays != null) Text(stringResource(Res.string.beni_stale, x.staleDays.toString()), style = BrainType.meta, color = c.amber)
        if (x.debt != null && x.equity != null) Text(stringResource(Res.string.beni_debt_equity, FinanceFormat.money(x.debt!!, x.currency, style), FinanceFormat.money(x.equity!!, x.currency, style)), style = BrainType.meta, color = c.t2)
    }
}

@Composable
private fun LiabilitiesCard(l: Liabilities, style: NumberStyle, onOpen: (String) -> Unit) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    BrainCard {
        Text(stringResource(Res.string.beni_liabilities), style = BrainType.cardTitle, color = c.t1)
        l.liabilities.forEach {
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(role = Role.Button) { onOpen(it.id) }.padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(it.name, style = BrainType.body, color = c.t1)
                    it.nextDue?.let { d -> Text(stringResource(Res.string.beni_next_due, date(d)), style = BrainType.meta, color = c.t3) }
                }
                Text(it.principalResidual?.let { v -> FinanceFormat.money(v, it.currency, style) } ?: stringResource(Res.string.not_available), style = BrainType.amount, color = c.t1, maxLines = 1)
            }
        }
        BasisLine(l.basis)
    }
}

@Composable
private fun Fact(label: String, value: String) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f))
        Text(value, style = BrainType.body, color = c.t1, maxLines = 1)
    }
}

@Composable
private fun Section(title: String) {
    Text(title, style = BrainType.overline, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.md))
}

@Composable
private fun methodLabel(method: String): String = stringResource(
    when (method) {
        "net_equity" -> Res.string.beni_method_net_equity
        "historical_cost" -> Res.string.beni_method_historical_cost
        else -> Res.string.beni_method_stake_value
    },
)

@Composable
private fun AssetDetailCard(x: BeniAsset, debts: List<BeniLiability>, style: NumberStyle, onOpenDebt: (String) -> Unit) {
    val date = rememberFriendlyDate()
    val c = BrainTheme.colors
    BrainCard {
        Text(x.name, style = BrainType.cardTitle, color = c.t1)
        Text(categoryLabel(x.category), style = BrainType.meta, color = c.t3)
        Text(stringResource(Res.string.beni_my_value), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        Text(x.value?.let { FinanceFormat.money(it, x.currency, style) } ?: stringResource(Res.string.beni_no_value), style = BrainType.amountHero, color = c.t1)
        val kind = when (x.valueKind) { "estimate" -> stringResource(Res.string.beni_estimate); "declared" -> stringResource(Res.string.beni_declared); else -> null }
        val line = listOfNotNull(kind, x.valueAsOf?.let { stringResource(Res.string.as_of, date(it)) }).joinToString(" · ")
        if (line.isNotEmpty()) Text(line, style = BrainType.meta, color = c.t3)
        if (x.stale && x.staleDays != null) Text(stringResource(Res.string.beni_stale, x.staleDays.toString()), style = BrainType.meta, color = c.amber)
        x.valueTotal?.takeIf { it != x.value }?.let { Fact(stringResource(Res.string.beni_value_total), FinanceFormat.money(it, x.currency, style)) }
        x.mySharePercent?.let { Fact(stringResource(Res.string.beni_my_share), ChartMath.percent(it / 100.0, style)) }
        x.owners.takeIf { it.size > 1 }?.forEach { Fact(it.person, ChartMath.percent(it.sharePercent / 100.0, style)) }
        x.reviewIntervalDays?.let { Fact(stringResource(Res.string.beni_review_every), pluralStringResource(Res.plurals.beni_days, it, it)) }
        x.pendingEstimate?.let { p ->
            Text(stringResource(Res.string.beni_pending_estimate, FinanceFormat.money(p.amount, p.currency, style), date(p.date)), style = BrainType.meta, color = c.amber, modifier = Modifier.padding(top = Space.sm))
        }

        val linked = BeniView.liabilitiesOf(x, debts)
        if (x.debt != null || linked.isNotEmpty()) {
            Section(stringResource(Res.string.beni_debt_section))
            x.debt?.let { Fact(stringResource(Res.string.beni_debt), FinanceFormat.money(it, x.currency, style)) }
            x.equity?.let { Fact(stringResource(Res.string.beni_equity), FinanceFormat.money(it, x.currency, style)) }
            x.ltv?.let { Fact(stringResource(Res.string.beni_ltv), ChartMath.percent(it / 100.0, style)) }
            linked.forEach { d ->
                Text(d.name + "  ›", style = BrainType.body, color = c.t1, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(role = Role.Button) { onOpenDebt(d.id) }.padding(top = Space.sm))
            }
        }
        x.purchase?.takeIf { it.price != null || it.date != null || it.fees != null || it.downPayment != null }?.let { p ->
            Section(stringResource(Res.string.beni_purchase_section))
            p.price?.let { Fact(stringResource(Res.string.beni_purchase_price), FinanceFormat.money(it, x.currency, style)) }
            p.date?.let { Fact(stringResource(Res.string.beni_purchase_date), date(it)) }
            p.fees?.let { Fact(stringResource(Res.string.beni_purchase_fees), FinanceFormat.money(it, x.currency, style)) }
            p.downPayment?.let { Fact(stringResource(Res.string.beni_purchase_down), FinanceFormat.money(it, x.currency, style)) }
        }
        x.stake?.let { st ->
            Section(stringResource(Res.string.beni_stake_section))
            Fact(stringResource(Res.string.beni_stake_company), st.entityName)
            st.stakePercent?.let { Fact(stringResource(Res.string.beni_stake_percent), ChartMath.percent(it / 100.0, style)) }
            st.units?.let { Fact(stringResource(Res.string.beni_stake_units), FinanceFormat.number(it, style.copy(hidden = false))) }
            Fact(stringResource(Res.string.beni_stake_cost), FinanceFormat.money(st.costBasis, x.currency, style))
            Fact(stringResource(Res.string.beni_stake_method), methodLabel(st.valuationMethod))
            st.shareholdersSummary?.let { Text(it, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs)) }
        }
    }
}

@Composable
private fun sourceLabel(source: String): String = stringResource(
    when (BeniView.sourceFamily(source)) {
        "manual" -> Res.string.beni_src_manual
        "purchase" -> Res.string.beni_src_purchase
        "appraisal" -> Res.string.beni_src_appraisal
        "import" -> Res.string.beni_src_import
        "provider" -> Res.string.beni_src_provider
        else -> Res.string.beni_src_other
    },
)

/** The valuations of one asset over time, newest first. A failed read leaves the rest of the detail on screen (the history can be off on a server). */
@Composable
private fun ValuationsCard(load: FinanceLoad<AssetValuations>, onRetry: () -> Unit, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.beni_valuations), style = BrainType.cardTitle, color = c.t1)
        when (load) {
            is FinanceLoad.Loading -> Text(stringResource(Res.string.beni_valuations_loading), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            is FinanceLoad.Unavailable -> {
                Text(stringResource(Res.string.beni_valuations_off), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
                TextButton(onClick = onRetry) { Text(stringResource(Res.string.state_retry)) }
            }
            is FinanceLoad.Ready -> {
                val rows = BeniView.newestFirst(load.data.valuations)
                if (rows.isEmpty()) Text(stringResource(Res.string.beni_valuations_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
                rows.forEachIndexed { i, v -> if (i > 0) HorizontalDivider(color = c.line); ValuationRow(v, style) }
                BasisLine(load.data.basis)
            }
        }
    }
}

@Composable
private fun ValuationRow(v: AssetValuation, style: NumberStyle) {
    val c = BrainTheme.colors
    val date = rememberFriendlyDate()
    Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(date(v.date), style = BrainType.body, color = c.t1)
                Text(listOf(sourceLabel(v.source), if (v.kind == "estimate") stringResource(Res.string.beni_estimate) else stringResource(Res.string.beni_declared)).joinToString(" · "), style = BrainType.meta, color = c.t3)
            }
            Text(FinanceFormat.money(v.amount, v.currency, style), style = BrainType.amount, color = if (BeniView.isPending(v)) c.t3 else c.t1, maxLines = 1)
        }
        if (v.low != null && v.high != null) Text(stringResource(Res.string.beni_range, FinanceFormat.money(v.low!!, v.currency, style), FinanceFormat.money(v.high!!, v.currency, style)), style = BrainType.meta, color = c.t3)
        v.note?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.meta, color = c.t2) }
        if (BeniView.isPending(v)) Text(stringResource(Res.string.beni_waiting_approval), style = BrainType.meta, color = c.amber)
    }
}

@Composable
private fun LiabilityDetailCard(d: BeniLiability, assets: List<BeniAsset>, style: NumberStyle, onOpenAsset: (String) -> Unit) {
    val date = rememberFriendlyDate()
    val c = BrainTheme.colors
    BrainCard {
        Text(d.name, style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.beni_owed), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.sm))
        Text(d.principalResidual?.let { FinanceFormat.money(it, d.currency, style) } ?: stringResource(Res.string.not_available), style = BrainType.amountHero, color = c.t1)
        d.residualAsOf?.let { Text(stringResource(Res.string.as_of, date(it)), style = BrainType.meta, color = c.t3) }
        if (d.stale && d.staleDays != null) Text(stringResource(Res.string.beni_stale, d.staleDays.toString()), style = BrainType.meta, color = c.amber)
        d.principalInitial?.let { Fact(stringResource(Res.string.beni_loan_initial), FinanceFormat.money(it, d.currency, style)) }
        d.rateAnnual?.let { r ->
            val kind = when (d.rateKind) { "fixed" -> stringResource(Res.string.beni_rate_fixed); "variable" -> stringResource(Res.string.beni_rate_variable); else -> null }
            Fact(stringResource(Res.string.beni_loan_rate), listOfNotNull(ChartMath.percent(r / 100.0, style), kind).joinToString(" · "))
        }
        d.instalment?.let { i ->
            val every = when (d.instalmentEvery) { "quarter" -> Res.string.beni_every_quarter; "year" -> Res.string.beni_every_year; else -> Res.string.beni_every_month }
            Fact(stringResource(Res.string.beni_loan_instalment), FinanceFormat.money(i, d.currency, style) + " " + stringResource(every))
        }
        d.nextDue?.let { Fact(stringResource(Res.string.beni_loan_next), date(it)) }
        d.maturityDate?.let { Fact(stringResource(Res.string.beni_loan_maturity), date(it)) }
        val linked = BeniView.assetsOf(d, assets)
        if (linked.isNotEmpty()) {
            Section(stringResource(Res.string.beni_loan_for))
            linked.forEach { a -> Text(a.name + "  ›", style = BrainType.body, color = c.t1, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(role = Role.Button) { onOpenAsset(a.id) }.padding(top = Space.sm)) }
        }
    }
}

@Composable
private fun EntitiesCard(e: Entities, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.beni_entities), style = BrainType.cardTitle, color = c.t1)
        e.entities.forEachIndexed { i, x ->
            if (i > 0) HorizontalDivider(color = c.line)
            EntityBlock(x, style)
        }
        BasisLine(e.basis)
    }
}

@Composable
private fun EntityBlock(x: BeniEntity, style: NumberStyle) {
    val date = rememberFriendlyDate()
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(x.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val sub = if (!x.accepted) stringResource(Res.string.beni_entity_invited)
                else listOf(stringResource(if (x.role == "owner") Res.string.beni_entity_owner else Res.string.beni_entity_member), stringResource(if (x.status == "closed") Res.string.beni_entity_closed else Res.string.beni_entity_active)).joinToString(" · ")
                Text(sub, style = BrainType.meta, color = c.t3)
            }
            x.equity?.let { Text(FinanceFormat.money(it, x.currency, style), style = BrainType.amount, color = c.t1, maxLines = 1) }
        }
        if (x.accepted) {
            x.equityAsOf?.let { Text(stringResource(Res.string.beni_entity_equity_as_of, date(it)), style = BrainType.meta, color = c.t3) }
            x.holders.forEach { Fact(if (it.thirdParty) stringResource(Res.string.beni_holder_other) else it.holderLabel, ChartMath.percent(it.percent / 100.0, style)) }
            x.unlistedPercent?.takeIf { it > 0.0 }?.let { Fact(stringResource(Res.string.beni_holder_unlisted), ChartMath.percent(it / 100.0, style)) }
        }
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
            else -> Res.string.beni_group_holdings
        },
    )
    Column(Modifier.fillMaxWidth().padding(top = Space.md)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(title, style = BrainType.overline, color = c.t3, modifier = Modifier.weight(1f))
            Text(sec.totals.joinToString("  ") { FinanceFormat.money(it.value, it.currency, style) }, style = BrainType.amount, color = c.t1, maxLines = 1)
        }
        if (sec.countNoValue > 0) Text(stringResource(Res.string.beni_group_no_value, sec.countNoValue.toString()), style = BrainType.meta, color = c.t3)
    }
}
