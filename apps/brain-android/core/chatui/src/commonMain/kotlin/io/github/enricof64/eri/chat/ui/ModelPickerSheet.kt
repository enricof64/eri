// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.SheetValue
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.conversation.ChatModels
import io.github.enricof64.eri.chat.conversation.ModelPins
import io.github.enricof64.eri.chatui.composer.modelPriceLabels
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.ReasoningLabels
import io.github.enricof64.eri.shared.history.ReasoningOptionDetail
import io.github.enricof64.eri.shared.history.StyleOption
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/** Which screen of the picker is open (SPEC §722). */
enum class PickerScreen { MODEL, EFFORT, SECOND }

/** How many cloud models ERI Code's pickers (no pinning) keep in the main group; the chat's are the person's pins. */
const val PICKER_MAIN_API = 3

/**
 * The picker's groups (pure, tested): «Local and phone» (the server's own models), «Cloud API» (the models the person pinned, in
 * their order, plus the selected one; none pinned = only the selected one, SPEC §722.9) and «More» (the other cloud models,
 * server order). [pins] null = a list that has no pinning (ERI Code's pickers): the first [PICKER_MAIN_API] in the server's order.
 */
data class PickerGroups(val local: List<CodeModelInfo>, val main: List<CodeModelInfo>, val more: List<CodeModelInfo>) {
    companion object {
        fun of(models: List<CodeModelInfo>, selected: String?, defaultId: String?, pins: List<String>? = null): PickerGroups {
            val rest = models.filter { it.id != defaultId }
            val local = rest.filter { ChatModels.location(it) != ModelLocation.API }
            val api = rest.filter { ChatModels.location(it) == ModelLocation.API }
            val ids = if (pins == null) api.take(PICKER_MAIN_API).map { it.id } else ModelPins.effective(rest, pins)
            val pinned = ids.mapNotNull { id -> api.firstOrNull { it.id == id } }
            val main = pinned + api.filter { it.id == selected && it !in pinned }
            return PickerGroups(local, main, api.filter { it !in main })
        }
    }
}

/**
 * The row at the top of «Local» that stands for «no model picked» (selected = null): ERI Chat's «Automatic» when the server names
 * no default model; ERI Code has no default (its session always has a model), so it hides the row, and the planner's list
 * names it «None».
 */
sealed interface PickerEmpty {
    /** «Automatic» (older server) or the default model's own row. */
    data object Auto : PickerEmpty
    /** No such row (the selection is always a listed model). */
    data object Hidden : PickerEmpty
    /** A named choice of «nothing» (ERI Code's planner: «No planner»). */
    data class Named(val label: String, val help: String) : PickerEmpty
}

/** True when [current] is a level the person picked that differs from the recommended one (the model chip shows a mark). */
fun isCustomEffort(recommended: String?, current: String?, options: List<String>): Boolean =
    options.isNotEmpty() && recommended != null && current != null && current != recommended

/** What the model chip says about thinking: the option in force, or null when the model offers no thinking choice. */
fun pillThinkingState(options: List<String>, current: String?): String? = current?.takeIf { options.isNotEmpty() }

/**
 * SPEC §722: «Seleziona modello» — the model list with the «Effort» row at the top, the levels screen, and the
 * «second opinion from» list. A bottom sheet (full width on a phone, 640 dp at most on a wide screen).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ModelPickerSheet(
    start: PickerScreen,
    models: List<CodeModelInfo>,
    selected: String?,
    localModel: String?,
    defaultModel: CodeModelInfo?,
    reasoningOptions: List<String>,
    reasoningOption: String?,
    reasoningRecommended: String?,
    reasoningLocked: Boolean,
    /** The model's own wording and hints for [reasoningOptions] (SPEC §839); empty = older server / not known. */
    reasoningDetails: List<ReasoningOptionDetail> = emptyList(),
    secondSelected: String?,
    onSelectModel: (String?) -> Unit,
    onReasoningOption: (String) -> Unit,
    onSecondPick: (String) -> Unit,
    onDismiss: () -> Unit,
    /** What the «nothing picked» row is (see [PickerEmpty]). */
    empty: PickerEmpty = PickerEmpty.Auto,
    /** ERI Code lists the models it cannot use dimmed; a row then says why (the registry's `reason`) in place of its description. */
    explainUnavailable: Boolean = false,
    /** A work space's list (own keys only, SPEC §73.2): the picker says why none of the person's cloud models is there. */
    spaceScoped: Boolean = false,
    /** SPEC §73.3: the person's pinned cloud models (null = never customised); [onTogglePin] null = no stars (ERI Code). */
    pins: List<String>? = null,
    onTogglePin: ((String) -> Unit)? = null,
    /** SPEC §842: the Style stops the answering model offers (the server's wording), the one in force and the pick; empty = no slider. */
    styleOptions: List<StyleOption> = emptyList(),
    style: Int? = null,
    onStyle: (Int) -> Unit = {},
) {
    val c = BrainTheme.colors
    var screen by remember { mutableStateOf(start) }
    var more by remember { mutableStateOf(false) }
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val lang = deviceLanguage()
    // A drag that starts while the sheet is still sliding open fights the opening animation (the sheet "jumps" and sticks
    // half way): the gestures only count once it has settled fully open.
    val settled = sheet.currentValue == SheetValue.Expanded && sheet.targetValue == SheetValue.Expanded
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet, containerColor = c.bg, sheetGesturesEnabled = settled) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding()) {
            val title = stringResource(when (screen) {
                PickerScreen.MODEL -> Res.string.picker_title
                PickerScreen.EFFORT -> Res.string.picker_effort
                PickerScreen.SECOND -> Res.string.second_opinion_pick_title
            })
            Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                if (screen == PickerScreen.EFFORT) {
                    RoundIcon(Icons.Rounded.ArrowBack, stringResource(Res.string.picker_back)) { screen = PickerScreen.MODEL }
                    Spacer(Modifier.width(8.dp))
                }
                Text(title, style = BrainType.cardTitle.copy(fontSize = 17.sp), color = c.t1, modifier = Modifier.weight(1f))
                RoundIcon(Icons.Rounded.Close, stringResource(Res.string.picker_close), onDismiss)
            }
            Column(Modifier.heightIn(max = 620.dp).verticalScroll(rememberScrollState()).padding(horizontal = 12.dp).padding(bottom = 20.dp)) {
                when (screen) {
                    PickerScreen.MODEL -> ModelScreen(
                        models, selected, localModel, defaultModel, empty, explainUnavailable, lang, more, { more = !more }, spaceScoped, pins, onTogglePin,
                        reasoningOptions.takeIf { it.isNotEmpty() && !reasoningLocked }, reasoningOption, reasoningRecommended,
                        onEffort = { screen = PickerScreen.EFFORT },
                        onPick = { id -> onSelectModel(id); onDismiss() },
                        styleOptions = styleOptions, style = style, onStyle = onStyle,
                    )
                    PickerScreen.EFFORT -> EffortScreen(reasoningOptions, reasoningOption, reasoningRecommended, reasoningDetails) { o ->
                        onReasoningOption(o); screen = PickerScreen.MODEL
                    }
                    PickerScreen.SECOND -> SecondScreen(models, secondSelected, lang) { id -> onSecondPick(id); onDismiss() }
                }
            }
        }
    }
}

@Composable
private fun RoundIcon(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(Modifier.size(32.dp).clip(RoundedCornerShape(50)).background(c.s2).clickable(role = Role.Button, onClick = onClick)
        .semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        Icon(icon, null, Modifier.size(18.dp), tint = c.t1)
    }
}

@Composable
private fun Card(content: @Composable () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)) { content() }
}

@Composable
private fun GroupLabel(text: String) {
    Text(text.uppercase(), style = BrainType.overline, color = BrainTheme.colors.t3, modifier = Modifier.padding(start = 8.dp, top = 14.dp, bottom = 6.dp))
}

@Composable
private fun Note(text: String) {
    Text(text, style = BrainType.label.copy(fontSize = 12.sp), color = BrainTheme.colors.t3, modifier = Modifier.padding(horizontal = 8.dp, vertical = 10.dp))
}

/** One model: name + tag, a one-line description, the price, and the check on the selected one. */
@Composable
private fun PickRow(name: String, loc: ModelLocation?, description: String, price: String?, spoken: String?, selected: Boolean, enabled: Boolean = true,
                    divider: Boolean = true,
                    /** SPEC §73.3: the star of a cloud model (true = pinned); null = no star. */
                    pinned: Boolean? = null, onPin: (() -> Unit)? = null, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        if (divider) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
        Row(
            Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable(enabled = enabled, role = Role.RadioButton, onClick = onClick)
                .padding(horizontal = 14.dp, vertical = 10.dp)
                .semantics { contentDescription = listOfNotNull(name, spoken).joinToString(", ") },
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(name, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold, fontSize = 14.5.sp), color = if (enabled) c.t1 else c.t3,
                        maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                    if (loc != null) {
                        Spacer(Modifier.width(7.dp))
                        ModelTag(loc)
                    }
                }
                if (description.isNotBlank()) Text(description, style = BrainType.label.copy(fontSize = 12.5.sp), color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis)
                if (price != null) Text(price, style = BrainType.label.copy(fontSize = 11.5.sp), color = c.t3, maxLines = 1)
            }
            Box(Modifier.width(24.dp), contentAlignment = Alignment.CenterEnd) {
                if (selected) Icon(Icons.Rounded.Check, null, Modifier.size(19.dp), tint = c.t1)
            }
            if (pinned != null && onPin != null) {
                val label = stringResource(if (pinned) Res.string.picker_unpin else Res.string.picker_pin, name)
                Box(Modifier.size(40.dp).clip(RoundedCornerShape(50)).clickable(role = Role.Button, onClick = onPin)
                    .semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
                    Icon(if (pinned) Icons.Rounded.Star else Icons.Rounded.StarBorder, null, Modifier.size(20.dp), tint = if (pinned) c.t1 else c.t3)
                }
            }
        }
    }
}

@Composable
private fun ModelScreen(
    models: List<CodeModelInfo>, selected: String?, localModel: String?, defaultModel: CodeModelInfo?, empty: PickerEmpty, explainUnavailable: Boolean, lang: String,
    moreOpen: Boolean, onToggleMore: () -> Unit, spaceScoped: Boolean, pins: List<String>?, onTogglePin: ((String) -> Unit)?, effortOptions: List<String>?, effort: String?, recommended: String?,
    onEffort: () -> Unit, onPick: (String?) -> Unit,
    styleOptions: List<StyleOption> = emptyList(), style: Int? = null, onStyle: (Int) -> Unit = {},
) {
    val c = BrainTheme.colors
    val comma = decimalComma()
    val groups = PickerGroups.of(models, selected, defaultModel?.id, pins)
    val pinnedIds = ModelPins.effective(models, pins).toSet()
    @Composable
    fun row(m: CodeModelInfo, divider: Boolean) {
        val p = modelPriceLabels(m, comma)
        // a row the person cannot pick says why (ERI Code lists them dimmed) instead of its description
        val why = m.reason?.takeIf { explainUnavailable && !m.available && it.isNotBlank() }?.let { stringResource(Res.string.code_model_unavailable, it) }
        val star = onTogglePin != null && ChatModels.location(m) == ModelLocation.API
        PickRow(m.label.ifBlank { m.id }, ChatModels.location(m), why ?: m.descriptionIn(lang), p?.text, p?.spoken, selected == m.id,
            enabled = m.available, divider = divider, pinned = if (star) m.id in pinnedIds else null,
            onPin = if (star) ({ onTogglePin?.invoke(m.id) }) else null) { onPick(m.id) }
    }
    if (effortOptions != null) {
        Card {
            Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable(role = Role.Button, onClick = onEffort).padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.picker_effort), style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1, modifier = Modifier.weight(1f))
                if (effort != null && effort == recommended) {
                    Text(stringResource(Res.string.picker_recommended), style = BrainType.label, color = c.t3)
                    Spacer(Modifier.width(6.dp))
                }
                Text(effort?.let { effortName(it) } ?: "", style = BrainType.body, color = c.t2)
                Icon(Icons.Rounded.ChevronRight, null, Modifier.size(18.dp), tint = c.t3)
            }
        }
    }
    if (styleOptions.isNotEmpty()) {
        // SPEC §842: the Style slider, as the server describes it (id + wording); a pick keeps the sheet open
        GroupLabel(stringResource(Res.string.picker_style))
        Card {
            styleOptions.forEachIndexed { i, o ->
                PickRow(o.labelIn(lang), null, "", null, null, o.id == style, divider = i > 0) { onStyle(o.id) }
            }
        }
        Note(stringResource(Res.string.picker_style_note))
    }
    GroupLabel(stringResource(Res.string.picker_group_local))
    Card {
        var first = true
        // the default model (or «Automatic» on an older server), then the phone's own, then the other server models
        if (defaultModel != null) {
            val p = modelPriceLabels(defaultModel, comma)
            PickRow(defaultModel.label.ifBlank { defaultModel.id }, ChatModels.location(defaultModel), defaultModel.descriptionIn(lang), p?.text, p?.spoken,
                selected == null, divider = false) { onPick(null) }
            first = false
        } else when (empty) {
            PickerEmpty.Auto -> {
                PickRow(stringResource(Res.string.model_auto), ModelLocation.SERVER, "", null, null, selected == null, divider = false) { onPick(null) }
                first = false
            }
            is PickerEmpty.Named -> {
                PickRow(empty.label, null, empty.help, null, null, selected == null, divider = false) { onPick(null) }
                first = false
            }
            PickerEmpty.Hidden -> {}
        }
        if (localModel != null) {
            PickRow(localModel, ModelLocation.LOCAL, stringResource(Res.string.picker_phone_desc), stringResource(Res.string.picker_free), null,
                selected == ChatModels.PHONE, divider = !first) { onPick(ChatModels.PHONE) }
            first = false
        }
        groups.local.forEach { m -> row(m, !first); first = false }
    }
    if (groups.main.isNotEmpty() || groups.more.isNotEmpty()) GroupLabel(stringResource(Res.string.picker_group_api))
    if (groups.main.isNotEmpty()) Card { groups.main.forEachIndexed { i, m -> row(m, i > 0) } }
    if (groups.more.isNotEmpty()) {
        Spacer(Modifier.height(10.dp))
        Card {
            Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable(role = Role.Button, onClick = onToggleMore).padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.picker_more), style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1)
                    Text(stringResource(Res.string.picker_more_count, groups.more.size), style = BrainType.label, color = c.t2)
                }
                Icon(if (moreOpen) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(18.dp), tint = c.t3)
            }
            // nothing pinned (a new person): the list is not hidden behind a second tap
            if (moreOpen || groups.main.isEmpty()) groups.more.forEach { m -> row(m, true) }
        }
    }
    if (groups.main.isNotEmpty() || groups.more.isNotEmpty()) Note(stringResource(Res.string.picker_api_note))
    if (spaceScoped) Note(stringResource(Res.string.picker_space_note))
    if (onTogglePin != null && (groups.main.isNotEmpty() || groups.more.isNotEmpty())) Note(stringResource(Res.string.picker_pin_note))
}

@Composable
internal fun effortName(option: String, details: List<ReasoningOptionDetail> = emptyList()): String = when (option) {
    ModelThinking.OFF, ModelThinking.ON -> optionName(option, details)
    else -> levelName(option, details)
}

@Composable
private fun EffortScreen(options: List<String>, current: String?, recommended: String?, details: List<ReasoningOptionDetail>, onPick: (String) -> Unit) {
    val c = BrainTheme.colors
    val lang = deviceLanguage()
    Card {
        options.forEachIndexed { i, o ->
            if (i > 0) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
            Row(Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable(role = Role.RadioButton) { onPick(o) }.padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.padding(vertical = 8.dp)) {
                    Text(effortName(o, details), style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1)
                    ReasoningLabels.hint(o, lang, details)?.let { Text(it, style = BrainType.label, color = c.t2) }
                }
                if (o == recommended) {
                    Spacer(Modifier.width(8.dp))
                    Text(stringResource(Res.string.picker_recommended), style = BrainType.label.copy(fontSize = 10.5.sp), color = c.t2,
                        modifier = Modifier.clip(RoundedCornerShape(50)).border(1.dp, c.line2, RoundedCornerShape(50)).padding(horizontal = 7.dp, vertical = 1.dp))
                }
                Spacer(Modifier.weight(1f))
                if (o == current) Icon(Icons.Rounded.Check, null, Modifier.size(19.dp), tint = c.t1)
            }
        }
    }
    Note(stringResource(Res.string.picker_effort_note))
}

@Composable
private fun SecondScreen(models: List<CodeModelInfo>, current: String?, lang: String, onPick: (String) -> Unit) {
    val comma = decimalComma()
    val apis = models.filter { it.paid && it.available }
    Card {
        apis.forEachIndexed { i, m ->
            val p = modelPriceLabels(m, comma)
            PickRow(m.label.ifBlank { m.id }, ChatModels.location(m), m.descriptionIn(lang), p?.text, p?.spoken, current == m.id, divider = i > 0) { onPick(m.id) }
        }
    }
    Note(stringResource(Res.string.second_opinion_pick_note))
}
