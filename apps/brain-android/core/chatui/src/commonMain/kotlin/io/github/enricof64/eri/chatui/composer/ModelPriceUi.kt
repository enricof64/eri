// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.model_currency_eur
import io.github.enricof64.eri.chatui.resources.model_currency_gbp
import io.github.enricof64.eri.chatui.resources.model_currency_usd
import io.github.enricof64.eri.chatui.resources.model_price
import io.github.enricof64.eri.chatui.resources.model_price_cache
import io.github.enricof64.eri.chatui.resources.model_price_free
import io.github.enricof64.eri.chatui.resources.model_price_spoken
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.isFreeToRun
import io.github.enricof64.eri.shared.history.price
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * What a picker row says about a model's cost: [text] is the small secondary line («$2 / $10 per M», «free»),
 * [spoken] the full sentence for screen readers («2 dollars input, 10 dollars output per million tokens»),
 * [detail] adds the cache-read price (kept out of the line).
 */
data class ModelPriceLabels(val text: String, val spoken: String, val detail: String = spoken)

/** The labels of a registry row; null when the price is not known (an API model without one shows nothing). */
@Composable
fun modelPriceLabels(m: CodeModelInfo?, decimalComma: Boolean): ModelPriceLabels? {
    if (m == null) return null
    if (m.isFreeToRun()) return stringResource(Res.string.model_price_free).let { ModelPriceLabels(it, it) }
    val p = m.price(decimalComma) ?: return null
    val word = when (p.currency) {
        "USD" -> stringResource(Res.string.model_currency_usd)
        "EUR" -> stringResource(Res.string.model_currency_eur)
        "GBP" -> stringResource(Res.string.model_currency_gbp)
        else -> p.currency
    }
    val spoken = stringResource(Res.string.model_price_spoken, "${p.inputAmount} $word", "${p.outputAmount} $word")
    val cache = p.cacheRead?.let { " (" + stringResource(Res.string.model_price_cache, it) + ")" } ?: ""
    return ModelPriceLabels(stringResource(Res.string.model_price, p.input, p.output), spoken, spoken + cache)
}

/** The price under a model's name: small, secondary, one line. */
@Composable
fun ModelPriceLine(price: ModelPriceLabels, modifier: Modifier = Modifier) {
    Text(price.text, style = BrainType.label.copy(fontSize = 11.sp), color = BrainTheme.colors.t2,
        maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = modifier)
}
