package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Lightbulb as LightbulbOutlined
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.shared.history.ModelThinking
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

/**
 * SPEC §123: the one reasoning selector — «No ragionamento» or «Ragiona · Alto ▾».
 * The chip always says what the next message will do; the menu lists the model's
 * options in the server's order (off first, then the levels).
 */
@Composable
fun ReasoningChip(options: List<String>, selected: String?, locked: Boolean, enabled: Boolean, onSelect: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val current = selected?.takeIf { it in options } ?: options.first()
    val on = current != ModelThinking.OFF
    val label = reasoningOptionLabel(current)
    val title = stringResource(Res.string.reasoning_level)
    val hint = stringResource(if (locked) Res.string.model_overrides_reasoning else Res.string.reasoning_hint)
    Box {
        ChatChip(
            label = label,
            selected = on && !locked,
            onClick = { open = true },
            enabled = enabled,
            icon = if (on && !locked) Icons.Rounded.Lightbulb else Icons.Outlined.LightbulbOutlined,
            height = 34.dp, fontSize = 12.5.sp,
            description = "$title: $label. $hint",
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { o ->
                DropdownMenuItem(
                    text = { Text(optionName(o)) },
                    leadingIcon = { RadioButton(selected = current == o, onClick = null) },
                    onClick = { open = false; onSelect(o) },
                )
            }
        }
    }
}

/** The chip's words: «No ragionamento», «Ragiona», «Ragiona · Alto» (also ERI Code's model lines, SPEC §125). */
@Composable
fun reasoningOptionLabel(option: String): String = when (option) {
    ModelThinking.OFF -> stringResource(Res.string.reasoning_selector_off)
    ModelThinking.ON -> stringResource(Res.string.reasoning_toggle)
    else -> stringResource(Res.string.reasoning_selector_on, levelName(option))
}

/** A menu entry: «No ragionamento», «Ragiona», or the level's name. */
@Composable
fun optionName(option: String): String = when (option) {
    ModelThinking.OFF -> stringResource(Res.string.reasoning_selector_off)
    ModelThinking.ON -> stringResource(Res.string.reasoning_toggle)
    else -> levelName(option)
}

/** A level's name: the usual four translated, any other the server's own. */
@Composable
fun levelName(level: String): String = when (level) {
    "low" -> stringResource(Res.string.reasoning_level_low)
    "medium" -> stringResource(Res.string.reasoning_level_medium)
    "high" -> stringResource(Res.string.reasoning_level_high)
    "xhigh" -> stringResource(Res.string.reasoning_level_xhigh)
    else -> level.replaceFirstChar { it.uppercase() }
}
