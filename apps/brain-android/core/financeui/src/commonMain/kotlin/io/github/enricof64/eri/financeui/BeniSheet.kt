// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import io.github.enricof64.eri.finance.AssetProfitability
import io.github.enricof64.eri.finance.AssetReturn
import io.github.enricof64.eri.finance.BeniAsset
import io.github.enricof64.eri.finance.BeniSheet
import io.github.enricof64.eri.finance.BeniUi
import io.github.enricof64.eri.finance.EditFailure
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// The property sheet of the Beni, below the asset detail: what the server says about the use and the rental analysis (drawn, never recomputed),
// and the one write of the app, a declared value that the person reviews and confirms.

@Composable
private fun Row2(label: String, value: String) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f))
        Text(value, style = BrainType.body, color = c.t1, maxLines = 1)
    }
}

/** Gain on purchase, the market indicator and the notes of any asset: facts the server computed. */
@Composable
internal fun SheetFacts(x: BeniAsset, style: NumberStyle) {
    val c = BrainTheme.colors
    if (x.gain == null && x.marketIndicator == null && x.notes.isNullOrBlank()) return
    BrainCard {
        x.gain?.let { g ->
            Row2(stringResource(Res.string.beni_gain), FinanceFormat.money(g, x.currency, style) + (x.gainPercent?.let { " (" + ChartMath.percent(it / 100.0, style) + ")" } ?: ""))
        }
        x.marketIndicator?.let { m ->
            Text(stringResource(Res.string.beni_mi_title), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.md))
            Row2(stringResource(Res.string.beni_mi_value), FinanceFormat.money(m.amount, m.currency, style))
            Text(
                listOfNotNull(
                    stringResource(Res.string.beni_mi_basis, FinanceFormat.number(m.areaM2, style.copy(hidden = false)), FinanceFormat.money(m.perM2, m.currency, style)),
                    m.source, m.asOf,
                ).joinToString(" · "),
                style = BrainType.meta, color = c.t3,
            )
            m.versusDeclaredPercent?.let { Text(stringResource(Res.string.beni_mi_vs, ChartMath.percent(it / 100.0, style)), style = BrainType.meta, color = c.t2) }
            Text(stringResource(Res.string.beni_mi_note), style = BrainType.meta, color = c.t3)
        }
        x.notes?.takeIf { it.isNotBlank() }?.let {
            Text(stringResource(Res.string.beni_notes), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.md))
            Text(it, style = BrainType.body, color = c.t1)
        }
    }
}

@Composable
private fun useLabel(subtype: String?): String? = subtype?.let {
    stringResource(
        when (it) {
            "residence_primary" -> Res.string.beni_use_primary
            "residence_secondary" -> Res.string.beni_use_secondary
            "rental" -> Res.string.beni_use_rental
            "for_sale" -> Res.string.beni_use_for_sale
            "land" -> Res.string.beni_use_land
            "garage" -> Res.string.beni_use_garage
            else -> Res.string.beni_use_other
        },
    )
}

/** How a property is used and, for a let one, how it is let. Read only: the use is set on the web page (the app has no approval path for it). */
@Composable
internal fun UseCard(x: BeniAsset, style: NumberStyle) {
    val c = BrainTheme.colors
    val use = useLabel(x.subtype) ?: return
    if (x.category != "real_estate") return
    BrainCard {
        Text(stringResource(Res.string.beni_use_title), style = BrainType.cardTitle, color = c.t1)
        Row2(stringResource(Res.string.beni_use_label), use)
        x.rental?.let { r ->
            r.mode?.let { m ->
                Row2(
                    stringResource(Res.string.beni_rent_mode),
                    stringResource(when (m) { "short_term" -> Res.string.beni_rent_short; "mixed" -> Res.string.beni_rent_mixed; else -> Res.string.beni_rent_fixed }),
                )
            }
            r.leaseStart?.let { Row2(stringResource(Res.string.beni_rent_since), it) }
            r.rentExpectedMonthly?.let { Row2(stringResource(Res.string.beni_rent_expected), FinanceFormat.money(it, x.currency, style)) }
            r.rentDay?.let { Row2(stringResource(Res.string.beni_rent_day), it.toString()) }
            if (r.incomeKeywords.isNotEmpty()) Row2(stringResource(Res.string.beni_rent_keywords), r.incomeKeywords.joinToString(", "))
        }
        Text(stringResource(Res.string.beni_use_web), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
    }
}

/** The rental analysis of a let property: income by source, costs, the loan, what is left, the average net per month, the yields and the last months. */
@Composable
internal fun ProfitCard(load: FinanceLoad<AssetProfitability>, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.beni_an_title), style = BrainType.cardTitle, color = c.t1)
        when (load) {
            is FinanceLoad.Loading -> Text(stringResource(Res.string.beni_an_loading), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            is FinanceLoad.Unavailable -> Text(stringResource(Res.string.beni_an_off), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
            is FinanceLoad.Ready -> ProfitBody(load.data, style)
        }
    }
}

@Composable
private fun moneyOrDash(v: Double?, ccy: String, style: NumberStyle): String = v?.let { FinanceFormat.money(it, ccy, style) } ?: stringResource(Res.string.not_available)

@Composable
private fun kindLabel(k: String): String = stringResource(
    when (k) {
        "rent" -> Res.string.beni_ck_rent
        "rent_short" -> Res.string.beni_ck_rent_short
        "condominium" -> Res.string.beni_ck_condominium
        "property_tax" -> Res.string.beni_ck_property_tax
        "insurance" -> Res.string.beni_ck_insurance
        "maintenance" -> Res.string.beni_ck_maintenance
        "utilities" -> Res.string.beni_ck_utilities
        "mortgage_interest" -> Res.string.beni_ck_mortgage_interest
        "mortgage_principal" -> Res.string.beni_ck_mortgage_principal
        "agency_fee" -> Res.string.beni_ck_agency_fee
        "condominium_extraordinary" -> Res.string.rt_ck_extraordinary
        "works" -> Res.string.rt_ck_works
        "furnishing" -> Res.string.rt_ck_furnishing
        else -> Res.string.beni_ck_other
    },
)

@Composable
private fun ProfitBody(p: AssetProfitability, style: NumberStyle) {
    val c = BrainTheme.colors
    Text(stringResource(Res.string.beni_an_period, p.dateFrom, p.dateTo), style = BrainType.meta, color = c.t3)
    p.warnings().forEach { Text(it, style = BrainType.meta, color = c.amber) }
    if (p.rentReceived == null) {
        Text(stringResource(Res.string.beni_an_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
        return
    }
    Row2(stringResource(Res.string.beni_an_received), moneyOrDash(p.rentReceived, p.currency, style))
    p.incomeByKind.forEach { (k, v) -> Row2("  " + kindLabel(k), FinanceFormat.money(v, p.currency, style)) }
    p.costsByKind.filterKeys { it != "mortgage_interest" && it != "mortgage_principal" }.forEach { (k, v) -> Row2(kindLabel(k), "-" + FinanceFormat.money(v, p.currency, style)) }
    Row2(stringResource(Res.string.beni_an_noi), moneyOrDash(p.noi, p.currency, style))
    p.financing?.let { Row2(stringResource(Res.string.beni_an_loan), "-" + FinanceFormat.money(it, p.currency, style)) }
    p.cashFlow?.let { Row2(stringResource(Res.string.beni_an_after_loan), FinanceFormat.money(it, p.currency, style)) }
    p.monthlyAvgNoi?.let {
        Row2(stringResource(Res.string.beni_an_avg), FinanceFormat.money(it, p.currency, style))
        Text(stringResource(Res.string.beni_an_avg_hint), style = BrainType.meta, color = c.t3)
    }
    p.grossYieldPurchase?.let { Row2(stringResource(Res.string.beni_an_y_purchase), ChartMath.percent(it / 100.0, style)) }
    p.netYieldPurchase?.let { Row2(stringResource(Res.string.beni_an_yn_purchase), ChartMath.percent(it / 100.0, style)) }
    p.grossYield?.let { Row2(stringResource(Res.string.beni_an_y_value), ChartMath.percent(it / 100.0, style)) }
    p.netYield?.let { Row2(stringResource(Res.string.beni_an_yn_value), ChartMath.percent(it / 100.0, style)) }
    if (p.months != null && p.monthsWithIncome != null) Row2(stringResource(Res.string.beni_an_months), stringResource(Res.string.beni_an_months_of, p.monthsWithIncome.toString(), p.months.toString()))
    if (p.nUnconfirmed > 0) Text(stringResource(Res.string.beni_an_unconfirmed, p.nUnconfirmed.toString()), style = BrainType.meta, color = c.amber)
    val months = BeniSheet.lastMonths(p, 12).reversed()
    if (months.isNotEmpty()) {
        Text(stringResource(Res.string.beni_an_monthly), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(top = Space.md))
        months.forEachIndexed { i, m ->
            if (i > 0) HorizontalDivider(color = c.line)
            Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(m.month, style = BrainType.body, color = c.t1)
                    Text(stringResource(Res.string.beni_an_month_line, FinanceFormat.money(m.income, p.currency, style), FinanceFormat.money(m.costs, p.currency, style)), style = BrainType.meta, color = c.t3)
                }
                Text(FinanceFormat.money(m.net, p.currency, style), style = BrainType.amount, color = c.t1, maxLines = 1)
            }
        }
    }
    BasisLine(p.basis)
}

private fun AssetProfitability.warnings(): List<String> = meta.warnings

/**
 * Record a declared value: type it, review the server's sentence in a dialog, confirm. Nothing is written before the confirmation, and the
 * write carries the revision of the review, so an asset that changed meanwhile is refused and the form is prepared again.
 */
@Composable
internal fun AddValueCard(x: BeniAsset, ui: BeniUi, onSubmit: (BeniSheet.ValueInput) -> Unit, onConfirm: () -> Unit, onCancel: () -> Unit, onDismiss: () -> Unit, style: NumberStyle) {
    val c = BrainTheme.colors
    var amount by rememberSaveable(x.id) { mutableStateOf("") }
    var day by rememberSaveable(x.id) { mutableStateOf("") }
    var note by rememberSaveable(x.id) { mutableStateOf("") }
    BrainCard {
        Text(stringResource(Res.string.beni_add_title), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.beni_add_hint, x.currency), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.xs))
        Column(verticalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
            OutlinedTextField(
                value = amount, onValueChange = { amount = it.take(14) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                label = { Text(stringResource(Res.string.beni_add_amount)) }, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                isError = ui.inputError == BeniSheet.ValueCheck.BadAmount,
            )
            OutlinedTextField(
                value = day, onValueChange = { day = it.take(10) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                label = { Text(stringResource(Res.string.beni_add_date)) }, isError = ui.inputError == BeniSheet.ValueCheck.BadDate,
            )
            OutlinedTextField(
                value = note, onValueChange = { note = it.take(200) }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                label = { Text(stringResource(Res.string.beni_add_note)) },
            )
            BrainButton(stringResource(Res.string.beni_add_review), onClick = { onSubmit(BeniSheet.ValueInput(amount, day, note)) }, enabled = !ui.busy && amount.isNotBlank())
        }
        val msg = when {
            ui.inputError == BeniSheet.ValueCheck.BadAmount -> stringResource(Res.string.beni_add_bad_amount)
            ui.inputError == BeniSheet.ValueCheck.BadDate -> stringResource(Res.string.beni_add_bad_date)
            ui.saved -> stringResource(Res.string.bg_edit_saved)
            ui.failure == EditFailure.Stale -> stringResource(Res.string.bg_edit_stale)
            ui.failure == EditFailure.NeedsCard -> stringResource(Res.string.bg_edit_needs_card)
            ui.failure == EditFailure.Off -> stringResource(Res.string.bg_edit_off)
            ui.failure is EditFailure.Invalid -> stringResource(Res.string.bg_edit_invalid, (ui.failure as EditFailure.Invalid).message)
            ui.failure != null -> stringResource(Res.string.bg_edit_error)
            else -> null
        }
        msg?.let {
            Text(it, style = BrainType.bodySmall, color = if (ui.saved) c.t2 else c.amber, modifier = Modifier.padding(top = Space.sm))
            TextButton(onClick = onDismiss) { Text(stringResource(Res.string.bg_edit_dismiss)) }
        }
    }
    ui.pendingValue?.let { p ->
        AlertDialog(
            onDismissRequest = { if (!ui.busy) onCancel() },
            title = { Text(stringResource(Res.string.bg_edit_title), style = BrainType.cardTitle, color = c.t1) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                    val v = (p.args["amount"] as? kotlinx.serialization.json.JsonPrimitive)?.content?.toDoubleOrNull()
                    Text(stringResource(Res.string.beni_add_confirm, x.name, v?.let { FinanceFormat.money(it, x.currency, style) } ?: ""), style = BrainType.amount, color = c.t1)
                    if (p.prepared.preview.isNotBlank()) {
                        Text(stringResource(Res.string.bg_edit_detail), style = BrainType.overline, color = c.t3)
                        Text(p.prepared.preview, style = BrainType.meta, color = c.t2)
                    }
                }
            },
            confirmButton = { TextButton(onClick = onConfirm, enabled = !ui.busy) { Text(stringResource(Res.string.bg_edit_confirm)) } },
            dismissButton = { TextButton(onClick = onCancel, enabled = !ui.busy) { Text(stringResource(Res.string.bg_edit_cancel)) } },
            containerColor = c.s1,
        )
    }
}

@Composable
private fun acqLabel(k: String): String = stringResource(
    when (k) {
        "notary" -> Res.string.rt_ak_notary
        "agency" -> Res.string.rt_ak_agency
        "furniture" -> Res.string.rt_ak_furniture
        "renovation" -> Res.string.rt_ak_renovation
        "tax" -> Res.string.rt_ak_tax
        else -> Res.string.rt_ak_other
    },
)

@Composable
private fun Head(textRes: org.jetbrains.compose.resources.StringResource) {
    Text(stringResource(textRes), style = BrainType.overline, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.md))
}

/**
 * Costs and return of a property (SPEC 922.13): what it cost to get, what it costs to run, what it brought in, and the return, over the whole holding and
 * the last years. Every figure is the server's; a figure it could not compute is shown as «not available», never as 0. Few numbers per block, a label on each.
 */
@Composable
internal fun ReturnCard(load: FinanceLoad<AssetReturn>, style: NumberStyle) {
    val c = BrainTheme.colors
    BrainCard {
        Text(stringResource(Res.string.rt_title), style = BrainType.cardTitle, color = c.t1)
        when (load) {
            is FinanceLoad.Loading -> Text(stringResource(Res.string.rt_loading), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(top = Space.sm))
            is FinanceLoad.Unavailable -> Text(stringResource(Res.string.rt_off), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(top = Space.sm))
            is FinanceLoad.Ready -> ReturnBody(load.data, style)
        }
    }
}

@Composable
private fun ReturnBody(r: AssetReturn, style: NumberStyle) {
    val c = BrainTheme.colors
    val ccy = r.currency
    fun pct(v: Double?): String? = v?.let { ChartMath.percent(it / 100.0, style) }
    Text(stringResource(Res.string.rt_explain), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
    // 1. what it cost
    Head(Res.string.rt_cost_title)
    val a = r.acquisition
    if (a.total == null) Text(stringResource(Res.string.rt_cost_no_price), style = BrainType.bodySmall, color = c.amber)
    else Row2(stringResource(Res.string.rt_cost_total), FinanceFormat.money(a.total!!, ccy, style))
    a.price?.let { Row2("  " + stringResource(Res.string.rt_cost_price), FinanceFormat.money(it, ccy, style)) }
    a.fees?.let { Row2("  " + stringResource(Res.string.rt_cost_fees), FinanceFormat.money(it, ccy, style)) }
    a.lines.forEach { l ->
        Row2("  " + acqLabel(l.kind), l.amount?.let { FinanceFormat.money(it, ccy, style) } ?: stringResource(Res.string.rt_cost_to_add))
    }
    if (a.total != null && !a.complete) Text(stringResource(Res.string.rt_cost_incomplete), style = BrainType.meta, color = c.amber)
    // 2. what it costs to run
    Head(Res.string.rt_run_title)
    if (r.yearlyRunningCost == null) Text(stringResource(Res.string.rt_run_none), style = BrainType.bodySmall, color = c.t2)
    else {
        r.monthlyRunningCost?.let { Row2(stringResource(Res.string.rt_run_month), FinanceFormat.money(it, ccy, style)) }
        Row2(stringResource(Res.string.rt_run_year), FinanceFormat.money(r.yearlyRunningCost!!, ccy, style))
        r.costsByKind.forEach { (k, v) -> Row2("  " + kindLabel(k), FinanceFormat.money(v, ccy, style)) }
    }
    if (r.missing.isNotEmpty() && r.operatingCosts != null) {
        Text(stringResource(Res.string.rt_run_missing, r.missing.map { kindLabel(it) }.joinToString(", ")), style = BrainType.meta, color = c.amber)
    }
    // 3. what it brought in
    Head(Res.string.rt_inc_title)
    if (r.income == null) Text(stringResource(Res.string.rt_inc_none), style = BrainType.bodySmall, color = c.t2)
    else {
        Row2(stringResource(Res.string.rt_inc_total), FinanceFormat.money(r.income!!, ccy, style))
        r.incomeByKind.forEach { (k, v) -> Row2("  " + kindLabel(k), FinanceFormat.money(v, ccy, style)) }
    }
    // 4. the return
    Head(Res.string.rt_ret_title)
    val na = stringResource(Res.string.not_available)
    r.yearsHeld?.let { Text(stringResource(Res.string.rt_ret_held, FinanceFormat.number(it, style.copy(hidden = false))), style = BrainType.meta, color = c.t3) }
    Row2(stringResource(Res.string.rt_ret_gross), pct(r.avgGrossYield) ?: na)
    Row2(stringResource(Res.string.rt_ret_net), pct(r.avgNetYield) ?: na)
    if (r.hasLoan) Row2(stringResource(Res.string.rt_ret_net_loan), pct(r.avgNetYieldAfterInterest) ?: na)
    Row2(stringResource(Res.string.rt_ret_coc), pct(r.cashOnCash) ?: na)
    r.paybackProgress?.let { Row2(stringResource(Res.string.rt_ret_progress), pct(it) ?: na) }
    r.paybackDate?.let { Row2(stringResource(Res.string.rt_ret_payback_on), it.take(7)) }
    r.paybackYearsRemaining?.let { Text(stringResource(Res.string.rt_ret_payback_left, FinanceFormat.number(it, style.copy(hidden = false))), style = BrainType.meta, color = c.t2) }
    r.meta.warnings.forEach { Text(it, style = BrainType.meta, color = c.amber) }
    // 5. year by year, the last three only
    val years = BeniSheet.lastYears(r)
    if (years.isNotEmpty()) {
        Head(Res.string.rt_year_title)
        years.forEachIndexed { i, y ->
            if (i > 0) HorizontalDivider(color = c.line)
            Column(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
                Text(if (y.partial) stringResource(Res.string.rt_year_partial, y.year.toString()) else y.year.toString(), style = BrainType.body, color = c.t1)
                Text(
                    stringResource(Res.string.rt_year_line, moneyOrDash(y.income, ccy, style), moneyOrDash(y.operatingCosts, ccy, style)),
                    style = BrainType.meta, color = c.t3,
                )
                Text(
                    listOfNotNull(
                        pct(y.grossYield)?.let { stringResource(Res.string.rt_ret_gross) + " " + it },
                        pct(y.netYield)?.let { stringResource(Res.string.rt_ret_net) + " " + it },
                    ).joinToString(" · "),
                    style = BrainType.meta, color = c.t2,
                )
                if ("mortgage_interest" in y.missing) Text(stringResource(Res.string.rt_year_interest_missing), style = BrainType.meta, color = c.amber)
            }
        }
    }
    Text(stringResource(Res.string.rt_edit_web), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.sm))
    BasisLine(r.basis)
}
