// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlin.math.floor
import kotlin.math.round

/**
 * What a model picker says about the cost of a model, from the price the server applies (the registry row's
 * `cost`: the same figures the web shows, nothing is recalculated here). Per million tokens: «$2 / $10 per M».
 *
 * [input], [output] and [cacheRead] carry the symbol; the `*Amount` forms are the bare numbers, for the spoken
 * description («2 dollars input, 10 dollars output per million tokens»).
 */
data class ModelPrice(
    val input: String,
    val output: String,
    val inputAmount: String,
    val outputAmount: String,
    val cacheRead: String?,
    val currency: String,
) {
    companion object {
        /** The price of a registry row, or null when it is not known (no figure, negative, or both zero: never «0»). */
        fun of(cost: ModelCost?, decimalComma: Boolean): ModelPrice? {
            val i = cost?.inputPerMtok ?: return null
            val o = cost.outputPerMtok ?: return null
            if (i < 0 || o < 0 || (i == 0.0 && o == 0.0)) return null
            val cur = cost.currency.ifBlank { "USD" }.uppercase()
            val rd = cost.cacheReadPerMtok?.takeIf { it >= 0 }
            return ModelPrice(
                input = withSymbol(amount(i, decimalComma), cur, decimalComma),
                output = withSymbol(amount(o, decimalComma), cur, decimalComma),
                inputAmount = amount(i, decimalComma),
                outputAmount = amount(o, decimalComma),
                cacheRead = rd?.let { withSymbol(amount(it, decimalComma), cur, decimalComma) },
                currency = cur,
            )
        }

        /** Whole amounts bare («2»), others with two to four decimals («0,10», «0,075»). */
        fun amount(v: Double, decimalComma: Boolean): String {
            if (v == floor(v) && v < 1e15) return v.toLong().toString()
            val scaled = round(v * 10_000).toLong()
            val int = scaled / 10_000
            var frac = (scaled % 10_000).toString().padStart(4, '0')
            while (frac.length > 2 && frac.endsWith("0")) frac = frac.dropLast(1)
            return int.toString() + (if (decimalComma) "," else ".") + frac
        }

        fun symbol(currency: String): String = when (currency.uppercase()) {
            "USD" -> "$"
            "EUR" -> "€"
            "GBP" -> "£"
            else -> currency.uppercase()
        }

        /** «2,50 €» where the decimal comma is used (Italian), «$2.50» elsewhere, like the web's Intl. */
        private fun withSymbol(num: String, currency: String, decimalComma: Boolean): String =
            if (decimalComma) "$num ${symbol(currency)}"
            else symbol(currency).let { if (it.length == 1) "$it$num" else "$it $num" }
    }
}

/** True when the picker row of this model should say «free»: a model that runs on the owner's own server. */
fun CodeModelInfo.isFreeToRun(): Boolean = !(paid || cloud)

/** The price to show for this row, or null (API model without a known price: no text at all). */
fun CodeModelInfo.price(decimalComma: Boolean): ModelPrice? = if (paid || cloud) ModelPrice.of(cost, decimalComma) else null
