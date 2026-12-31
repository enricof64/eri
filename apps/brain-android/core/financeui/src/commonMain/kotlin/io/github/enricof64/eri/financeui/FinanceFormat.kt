// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.math.abs
import kotlin.math.round

/** How numbers are written in the language of the screen: the separators and where the currency symbol goes come from the string resources. */
data class NumberStyle(
    val thousands: String = ",",
    val decimal: String = ".",
    /** `%1$s` is the currency symbol, `%2$s` the number: `%1$s%2$s` (€1,234) or `%2$s %1$s` (1.234 €). */
    val pattern: String = "%1\$s%2\$s",
    /** The person chose to hide amounts: every figure written through [FinanceFormat] becomes [FinanceFormat.MASK]. */
    val hidden: Boolean = false,
)

/** Amounts as the screens write them (pure, so the tests pin it). The contract sends plain numbers and a currency code. */
object FinanceFormat {
    const val MINUS = "−"

    /** What a hidden amount shows (and what a screen reader reads: never the figure). */
    const val MASK = "••••"

    fun symbol(currency: String): String = when (currency.uppercase()) {
        "EUR" -> "€"
        "USD" -> "$"
        "GBP" -> "£"
        "CHF" -> "CHF"
        else -> currency.uppercase()
    }

    /** `1234567.8` → `1,234,568` (or with [cents] `1,234,567.80`); never a sign. */
    fun number(v: Double, style: NumberStyle, cents: Boolean = false): String {
        if (style.hidden) return MASK
        val unit = if (cents) 100.0 else 1.0
        val scaled = round(abs(v) * unit).toLong()
        val whole = if (cents) scaled / 100 else scaled
        val digits = whole.toString()
        val grouped = buildString {
            digits.forEachIndexed { i, ch ->
                if (i > 0 && (digits.length - i) % 3 == 0) append(style.thousands)
                append(ch)
            }
        }
        return if (cents) grouped + style.decimal + (scaled % 100).toString().padStart(2, '0') else grouped
    }

    /** `−€1,234`; a zero (or a value that rounds to zero) has no sign. */
    fun money(v: Double, currency: String, style: NumberStyle, cents: Boolean = false): String {
        val body = style.pattern.replace("%1\$s", symbol(currency)).replace("%2\$s", number(v, style, cents))
        if (style.hidden) return body
        val isZero = round(abs(v) * (if (cents) 100.0 else 1.0)) == 0.0
        return if (v < 0 && !isZero) MINUS + body else body
    }

    /** `+€12` / `−€12`: a movement, where the direction matters. */
    fun signed(v: Double, currency: String, style: NumberStyle, cents: Boolean = true): String {
        val isZero = round(abs(v) * (if (cents) 100.0 else 1.0)) == 0.0
        val body = money(abs(v), currency, style, cents)
        if (style.hidden) return body
        return if (isZero) body else (if (v > 0) "+" else MINUS) + body
    }

    /** A share such as `50` or `67.97` (two decimals at most, none when whole), with the decimal mark of the screen's language; no percent sign. */
    fun share(percent: Double, style: NumberStyle): String {
        val hundredths = round(percent * 100).toLong()
        val whole = hundredths / 100
        val frac = (hundredths % 100).toString().padStart(2, '0').trimEnd('0')
        return if (frac.isEmpty()) whole.toString() else whole.toString() + style.decimal + frac
    }
}
