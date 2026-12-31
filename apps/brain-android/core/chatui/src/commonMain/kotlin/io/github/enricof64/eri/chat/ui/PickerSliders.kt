// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.shared.history.ReasoningLabels
import io.github.enricof64.eri.shared.history.ReasoningOptionDetail
import io.github.enricof64.eri.shared.history.StyleOption
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The ONE stepped slider of the model picker (reasoning and style), shared by ERI Chat, ERI Code and the project sheet:
 * they all open [ModelPickerSheet]. [labels] are the stops' wording (same order as [steps]); a drag snaps to a stop, ticks
 * lightly on each one and commits on release (a TalkBack/VoiceOver adjustment commits at once). [recommended] marks a stop.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun StepSlider(
    title: String,
    steps: PickerSteps<*>,
    labels: List<String>,
    index: Int,
    onCommit: (Int) -> Unit,
    recommendedLabel: String? = null,
    spoken: List<String> = labels,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val haptic = LocalHapticFeedback.current
    // the thumb follows the finger; it re-syncs whenever the stored value changes (key = index)
    var shown by remember(index) { mutableStateOf(index) }
    val last = steps.last
    val rec = steps.recommended?.takeIf { steps.adjustable }
    val isRec = rec != null && rec == shown
    Column(modifier.fillMaxWidth().padding(vertical = 4.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(title, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold, fontSize = BrainFontSize.s14_5), color = c.t1, modifier = Modifier.weight(1f))
            if (isRec && recommendedLabel != null) {
                Text(recommendedLabel, style = BrainType.label.copy(fontSize = BrainFontSize.s11), color = c.t2,
                    modifier = Modifier.border(1.dp, c.line2, CircleShape).padding(horizontal = 7.dp, vertical = 1.dp))
                Spacer(Modifier.width(8.dp))
            }
            Text(labels.getOrElse(shown) { "" }, style = BrainType.body.copy(fontSize = BrainFontSize.s14_5), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        val description = spoken.getOrElse(shown) { "" } + if (isRec && recommendedLabel != null) ", $recommendedLabel" else ""
        Slider(
            value = shown.toFloat(),
            onValueChange = { v ->
                val i = steps.snap(v)
                if (i != shown) { shown = i; haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove) }
            },
            onValueChangeFinished = { if (shown != index) onCommit(shown) },
            enabled = steps.adjustable,
            valueRange = 0f..last.coerceAtLeast(1).toFloat(),
            steps = steps.steps,
            modifier = Modifier.fillMaxWidth().height(48.dp).semantics { contentDescription = title; stateDescription = description },
            thumb = {
                Box(Modifier.size(28.dp).shadow(3.dp, CircleShape).background(Color.White, CircleShape).border(1.dp, c.line2, CircleShape))
            },
            track = { state ->
                val fraction = if (last == 0) 0f else (state.value / last).coerceIn(0f, 1f)
                val adjustable = steps.adjustable
                Canvas(Modifier.fillMaxWidth().height(20.dp)) {
                    val h = 6.dp.toPx(); val y = (size.height - h) / 2
                    val corner = CornerRadius(h / 2)
                    drawRoundRect(c.line2, Offset(0f, y), Size(size.width, h), corner)
                    if (adjustable) drawRoundRect(c.t1, Offset(0f, y), Size(size.width * fraction, h), corner)
                    if (adjustable) for (i in 0..last) {
                        val x = size.width * i / last
                        drawCircle(if (x <= size.width * fraction) c.bg else c.t3, 1.6.dp.toPx(), Offset(x, size.height / 2))
                    }
                    // the recommended stop: a small ring above the track
                    if (rec != null) drawCircle(c.t2, 4.dp.toPx(), Offset(size.width * rec / last, 1.dp.toPx() + 3.dp.toPx()), style = Stroke(1.5.dp.toPx()))
                }
            },
        )
        if (steps.adjustable) Row(Modifier.fillMaxWidth().padding(horizontal = 2.dp), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(labels.first(), style = BrainType.label.copy(fontSize = BrainFontSize.s11_5), color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
            Spacer(Modifier.width(8.dp))
            Text(labels.last(), style = BrainType.label.copy(fontSize = BrainFontSize.s11_5), color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
        }
    }
}

/**
 * The picker's one compact card (shared by every caller of [ModelPickerSheet]): the reasoning slider, when the model thinks
 * and the level is the person's to choose ([effortOptions] non-null), then the style slider, when the model's style is
 * adjustable now ([styleOptions] non-empty), with the one-line caption. What a step stores/sends is unchanged: the option id
 * through [onEffort], the style id through [onStyle].
 */
@Composable
internal fun PickerSliders(
    effortOptions: List<String>?, effort: String?, recommended: String?, effortDetails: List<ReasoningOptionDetail>, onEffort: (String) -> Unit,
    styleOptions: List<StyleOption>, style: Int?, onStyle: (Int) -> Unit, lang: String,
) {
    val c = BrainTheme.colors
    val hasEffort = !effortOptions.isNullOrEmpty()
    val hasStyle = styleOptions.isNotEmpty()
    if (!hasEffort && !hasStyle) return
    Column(Modifier.fillMaxWidth().background(c.s1, androidx.compose.foundation.shape.RoundedCornerShape(Radii.field))
        .border(1.dp, c.line, androidx.compose.foundation.shape.RoundedCornerShape(Radii.field)).padding(horizontal = 14.dp, vertical = 8.dp)) {
        if (hasEffort && effortOptions != null) {
            val steps = PickerSteps.reasoning(effortOptions, recommended)
            val labels = effortOptions.map { effortName(it, effortDetails) }
            val spoken = effortOptions.mapIndexed { i, o -> listOfNotNull(labels[i], ReasoningLabels.hint(o, lang, effortDetails)).joinToString(". ") }
            StepSlider(stringResource(Res.string.picker_effort), steps, labels, steps.indexOf(effort), { effortOptions.getOrNull(it)?.let(onEffort) },
                recommendedLabel = stringResource(Res.string.picker_recommended), spoken = spoken)
        }
        if (hasStyle) {
            if (hasEffort) Box(Modifier.fillMaxWidth().padding(vertical = 4.dp).height(1.dp).background(c.line))
            val steps = PickerSteps.style(styleOptions)
            val byId = styleOptions.associateBy { it.id }
            val labels = steps.stops.map { byId[it]?.labelIn(lang) ?: it.toString() }
            StepSlider(stringResource(Res.string.picker_style), steps, labels, steps.indexOf(style), { steps.stops.getOrNull(it)?.let(onStyle) })
            Text(stringResource(Res.string.picker_style_note), style = BrainType.label.copy(fontSize = BrainFontSize.s12), color = c.t3, modifier = Modifier.padding(top = 2.dp, bottom = 4.dp))
        }
    }
}
