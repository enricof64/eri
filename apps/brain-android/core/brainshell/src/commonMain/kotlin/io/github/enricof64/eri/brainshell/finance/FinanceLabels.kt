// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.Money
import kotlin.math.abs
import org.jetbrains.compose.resources.stringResource

/** Amounts and ratios of the finance screens, in the phone's locale (the contract sends plain numbers and a currency). */
internal object FinanceFmt {
    fun money(v: Double, currency: String, cents: Boolean = false): String = Money.eur(v, cents, currency)

    fun signed(v: Double, currency: String, cents: Boolean = false): String =
        (if (v > 0) "+" else if (v < 0) "−" else "") + Money.eur(abs(v), cents, currency)

    /** A fraction as a signed percentage: 0.052 → «+5,2%». */
    fun ratio(r: Double): String = Money.pct(r * 100)
}

@Composable
internal fun viewLabel(view: String): String = stringResource(
    when (view) {
        "total" -> Res.string.fin_nw_total
        "financial" -> Res.string.fin_nw_financial
        else -> Res.string.fin_nw_net
    },
)

@Composable
internal fun viewShort(view: String): String = stringResource(
    when (view) {
        "total" -> Res.string.fin_nwshort_total
        "financial" -> Res.string.fin_nwshort_financial
        else -> Res.string.fin_nwshort_net
    },
)

/** «1M», «YTD», «All»: the chip of a period. */
@Composable
internal fun periodShort(code: String): String = stringResource(
    when (code) {
        "1D" -> Res.string.fin_pshort_1d
        "7D" -> Res.string.fin_pshort_7d
        "3M" -> Res.string.fin_pshort_3m
        "6M" -> Res.string.fin_pshort_6m
        "YTD" -> Res.string.fin_pshort_ytd
        "1Y" -> Res.string.fin_pshort_1y
        "ALL" -> Res.string.fin_pshort_all
        else -> Res.string.fin_pshort_1m
    },
)

/** «last month»: the period as a phrase, for the change and for the question to the advisor. */
@Composable
internal fun periodLong(code: String): String = stringResource(
    when (code) {
        "1D" -> Res.string.fin_period_1d
        "7D" -> Res.string.fin_period_7d
        "3M" -> Res.string.fin_period_3m
        "6M" -> Res.string.fin_period_6m
        "YTD" -> Res.string.fin_period_ytd
        "1Y" -> Res.string.fin_period_1y
        "ALL" -> Res.string.fin_period_all
        else -> Res.string.fin_period_1m
    },
)

@Composable
internal fun attentionKindLabel(kind: String): String = stringResource(
    when (kind) {
        "frozen_account" -> Res.string.fin_attention_frozen_account
        "consent_expiring" -> Res.string.fin_attention_consent_expiring
        "anomaly" -> Res.string.fin_attention_anomaly
        "missing_price" -> Res.string.fin_attention_missing_price
        "negative_cash" -> Res.string.fin_attention_negative_cash
        else -> Res.string.fin_attention_stale_prices
    },
)

@Composable
internal fun severityLabel(severity: String): String = stringResource(
    when (severity) {
        "alert" -> Res.string.fin_severity_alert
        "warn" -> Res.string.fin_severity_warn
        else -> Res.string.fin_severity_info
    },
)

@Composable
internal fun allocDimLabel(dim: String): String = stringResource(
    when (dim) {
        "type" -> Res.string.fin_alloc_dim_type
        "class" -> Res.string.fin_alloc_dim_class
        else -> Res.string.fin_alloc_dim_asset
    },
)

@Composable
internal fun kindLabel(kind: String): String = stringResource(if (kind == "bank") Res.string.fin_kind_bank else Res.string.fin_kind_investment)

/** The label of a movement type («Purchase», «Dividend», …); a type the app does not know is shown as the server sent it. */
@Composable
internal fun movementLabel(type: String): String = when (FinanceView.movementKey(type)) {
    "buy" -> stringResource(Res.string.fin_movement_buy)
    "sell" -> stringResource(Res.string.fin_movement_sell)
    "dividend" -> stringResource(Res.string.fin_movement_dividend)
    "deposit" -> stringResource(Res.string.fin_movement_deposit)
    "withdrawal" -> stringResource(Res.string.fin_movement_withdrawal)
    "fee" -> stringResource(Res.string.fin_movement_fee)
    "interest" -> stringResource(Res.string.fin_movement_interest)
    "tax" -> stringResource(Res.string.fin_movement_tax)
    "transfer" -> stringResource(Res.string.fin_movement_transfer)
    else -> type
}

/** A quantity of units (shares): up to four decimals, trailing zeros dropped. */
internal fun units(v: Double): String = io.github.enricof64.eri.brainshell.sections.formatDecimal(v, if (v % 1.0 == 0.0) 0 else 4, grouping = true)
