// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.Dividend
import io.github.enricof64.eri.finance.Returns
import kotlin.math.abs
import kotlin.math.round

/** The five blocks of an investment account; one is drawn at a time. */
internal enum class InvSection { POSITIONS, PERFORMANCE, LOTS, MOVEMENTS, DIVIDENDS }

/** The movement types the screen writes in words; anything else is shown exactly as it arrived. */
internal enum class MovementKind { PURCHASE, SALE, DIVIDEND, DEPOSIT, WITHDRAWAL, FEE, INTEREST, TAX, TRANSFER }

/** Where a return comes from. */
internal enum class ReturnSource { PROVIDER, COMPUTED, OTHER, NONE }

/**
 * What the investment detail writes, pure so the tests pin it. Nothing here computes a return: a figure the contract did not give
 * is [DASH], never zero; the two returns are read separately and never combined.
 */
internal object InvestmentDetailMath {
    /** A figure that is not there. Never "0%" and never "0". */
    const val DASH = "—"

    /** `0.071` → `+7.1%`, `-0.05` → `−5%`, null → [DASH]; decimal mark of the language. */
    fun ratio(r: Double?, style: NumberStyle): String {
        if (r == null) return DASH
        val p = ChartMath.percent(r, style)
        return if (r > 0 && p != "0%") "+$p" else p
    }

    /** The whole share, `0.64` → `64%` (a weight has no sign). */
    fun weight(w: Double, style: NumberStyle): String = ChartMath.percent(w, style)

    fun money(v: Double?, currency: String, style: NumberStyle, signed: Boolean = false, cents: Boolean = false): String = when {
        v == null -> DASH
        signed -> FinanceFormat.signed(v, currency, style, cents)
        else -> FinanceFormat.money(v, currency, style, cents)
    }

    /** A quantity of units: up to four decimals, none when whole. Not an amount of money, so it is never masked. */
    fun quantity(q: Double, style: NumberStyle): String {
        val tenThousandths = round(abs(q) * 10000).toLong()
        val whole = tenThousandths / 10000
        val frac = (tenThousandths % 10000).toString().padStart(4, '0').trimEnd('0')
        val body = FinanceFormat.number(whole.toDouble(), style.copy(hidden = false)) + if (frac.isEmpty()) "" else style.decimal + frac
        return if (q < 0 && tenThousandths != 0L) FinanceFormat.MINUS + body else body
    }

    /** True when the provider (or ERI) gave at least one of the two returns; with none the screen says "not available", not "0%". */
    fun hasAnyReturn(r: Returns): Boolean = r.twr != null || r.twrAnnualised != null || r.mwrAnnualised != null

    fun source(r: Returns): ReturnSource = when (r.source.lowercase()) {
        "provider" -> ReturnSource.PROVIDER
        "computed" -> ReturnSource.COMPUTED
        "", "none" -> ReturnSource.NONE
        else -> ReturnSource.OTHER
    }

    /** The label the contract sent, unless it is blank or the stock one (then the screen's own, translated, wording is used): null = use the own wording. */
    fun customLabel(sent: String, stock: String): String? = sent.trim().takeIf { it.isNotEmpty() && !it.equals(stock, ignoreCase = true) }

    /** `BUY`, `buy`, `Purchase` → [MovementKind.PURCHASE]; null for a type this client does not know. */
    fun kind(type: String): MovementKind? = when (type.trim().uppercase().replace('-', '_').replace(' ', '_')) {
        "BUY", "PURCHASE" -> MovementKind.PURCHASE
        "SELL", "SALE" -> MovementKind.SALE
        "DIVIDEND" -> MovementKind.DIVIDEND
        "DEPOSIT", "CONTRIBUTION", "CASH_IN" -> MovementKind.DEPOSIT
        "WITHDRAWAL", "WITHDRAW", "CASH_OUT" -> MovementKind.WITHDRAWAL
        "FEE", "COMMISSION" -> MovementKind.FEE
        "INTEREST" -> MovementKind.INTEREST
        "TAX" -> MovementKind.TAX
        "TRANSFER", "TRANSFER_IN", "TRANSFER_OUT" -> MovementKind.TRANSFER
        else -> null
    }

    /** A type in words is chosen by the screen; for an unknown one this is what to write: the type as sent (a blank one is a dash). */
    fun unknownType(type: String): String = type.trim().ifEmpty { DASH }

    fun total(d: List<Dividend>): Double = d.sumOf { it.amount }

    /** The payments oldest first, at most [max] of the latest: the order and the size of the bars. */
    fun barPayments(d: List<Dividend>, max: Int = 24): List<Dividend> = d.sortedBy { it.date }.takeLast(max)

    /** Bar heights 0..1 of [d] (oldest first) on one scale; with amounts hidden every bar is the same neutral height. */
    fun barFractions(d: List<Dividend>, hidden: Boolean): List<Float> {
        val values = d.map { it.amount }
        return ChartMath.barFractions(values, ChartMath.niceCeil(values.maxOrNull() ?: 0.0), hidden)
    }

    /** Newest first, for the list. */
    fun newestFirst(d: List<Dividend>): List<Dividend> = d.sortedByDescending { it.date }
}
