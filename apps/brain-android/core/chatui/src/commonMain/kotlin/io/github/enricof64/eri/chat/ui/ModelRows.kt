// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.ReasoningLabels
import io.github.enricof64.eri.shared.history.ReasoningOptionDetail
import io.github.enricof64.eri.chatui.composer.ModelPriceLabels
import io.github.enricof64.eri.chatui.composer.ModelPriceLine
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** One compact picker row: the model's own name and, right of it, a coloured tag of where it runs (SPEC §197). */
@Composable
fun ModelRow(name: String, loc: ModelLocation, price: ModelPriceLabels? = null) {
    // the price sits under the name (one line, secondary); a screen reader gets one sentence instead of the pieces
    val where = locationTag(loc)
    val a11y = if (price == null) Modifier
        else Modifier.clearAndSetSemantics { contentDescription = "$name, $where, ${price.detail}" }
    Row(a11y, verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f, fill = false)) {
            Text(name, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (price != null) ModelPriceLine(price)
        }
        Spacer(Modifier.width(Space.sm))
        ModelTag(loc)
    }
}

/** A menu entry: the server's wording of the option; the app's own strings only when an older server sent none. */
@Composable
fun optionName(option: String, details: List<ReasoningOptionDetail> = emptyList()): String {
    ReasoningLabels.resolve(option, androidx.compose.ui.text.intl.Locale.current.language, details)?.let { return it }
    return when (option) {
        ModelThinking.OFF -> stringResource(Res.string.reasoning_selector_off)
        ModelThinking.ON -> stringResource(Res.string.reasoning_toggle)
        else -> levelName(option, details)
    }
}

/**
 * A level's name: the server's wording (SPEC §831). OLDER-SERVER FALLBACK: when the server sent no label for [level],
 * the usual ones are translated from the app's resources and any other is shown as sent.
 */
@Composable
fun levelName(level: String, details: List<ReasoningOptionDetail> = emptyList()): String {
    ReasoningLabels.resolve(level, androidx.compose.ui.text.intl.Locale.current.language, details)?.let { return it }
    return when (level) {
        "low" -> stringResource(Res.string.reasoning_level_low)
        "medium" -> stringResource(Res.string.reasoning_level_medium)
        "high" -> stringResource(Res.string.reasoning_level_high)
        "xhigh" -> stringResource(Res.string.reasoning_level_xhigh)
        "max" -> stringResource(Res.string.reasoning_level_max)
        "ultra" -> stringResource(Res.string.reasoning_level_ultra)
        else -> level.replaceFirstChar { it.uppercase() }
    }
}
