package io.github.enricof64.eri.chatui.composer

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Lightbulb as LightbulbOutlined
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.TravelExplore
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.intl.Locale
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chatui.ChatController
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_cancel
import io.github.enricof64.eri.chatui.resources.second_opinion_header
import io.github.enricof64.eri.chatui.resources.second_opinion_chip
import io.github.enricof64.eri.chatui.resources.chat_ctx_auto
import io.github.enricof64.eri.chatui.resources.chat_ctx_auto_off
import io.github.enricof64.eri.chatui.resources.chat_ctx_condense_now
import io.github.enricof64.eri.chatui.resources.chat_ctx_condensed_many
import io.github.enricof64.eri.chatui.resources.chat_ctx_condensed_once
import io.github.enricof64.eri.chatui.resources.chat_ctx_description
import io.github.enricof64.eri.chatui.resources.chat_ctx_err_busy
import io.github.enricof64.eri.chatui.resources.chat_ctx_err_failed
import io.github.enricof64.eri.chatui.resources.chat_ctx_err_nothing
import io.github.enricof64.eri.chatui.resources.chat_ctx_err_read_only
import io.github.enricof64.eri.chatui.resources.chat_ctx_title
import io.github.enricof64.eri.chatui.resources.chat_ctx_usage
import io.github.enricof64.eri.chatui.resources.chat_ctx_usage_estimated
import io.github.enricof64.eri.chatui.resources.chat_deep_search
import io.github.enricof64.eri.chatui.resources.chat_deep_search_hint
import io.github.enricof64.eri.chatui.resources.chat_level_high
import io.github.enricof64.eri.chatui.resources.chat_level_low
import io.github.enricof64.eri.chatui.resources.chat_level_max
import io.github.enricof64.eri.chatui.resources.chat_level_medium
import io.github.enricof64.eri.chatui.resources.chat_level_xhigh
import io.github.enricof64.eri.chatui.resources.chat_model_auto
import io.github.enricof64.eri.chatui.resources.chat_model_auto_short
import io.github.enricof64.eri.chatui.resources.chat_model_selector
import io.github.enricof64.eri.chatui.resources.chat_paid_ok
import io.github.enricof64.eri.chatui.resources.chat_paid_text
import io.github.enricof64.eri.chatui.resources.chat_paid_title
import io.github.enricof64.eri.chatui.resources.chat_reasoning_cost_hint
import io.github.enricof64.eri.chatui.resources.chat_reasoning_hint
import io.github.enricof64.eri.chatui.resources.chat_reasoning_level
import io.github.enricof64.eri.chatui.resources.chat_reasoning_off
import io.github.enricof64.eri.chatui.resources.chat_reasoning_on
import io.github.enricof64.eri.chatui.resources.chat_reasoning_title
import io.github.enricof64.eri.chatui.resources.chat_tag_api
import io.github.enricof64.eri.chatui.resources.chat_tag_server
import io.github.enricof64.eri.chatui.resources.chat_total
import io.github.enricof64.eri.shared.history.ChatContext
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.location
import io.github.enricof64.eri.ui.components.ContextRingButton
import io.github.enricof64.eri.ui.components.ContextRingLabels
import io.github.enricof64.eri.ui.components.ContextRingMath
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The row above the chat field: model picker (with the coloured local/API tag), thinking selector, Deep Search,
 * the context ring and, on an API model, what the chat cost. Drawn only when the host turned the composer on
 * ([ChatController.composer] is not null). The state lives in the shared [ComposerModel].
 */
@Composable
fun ComposerControls(controller: ChatController, s: ConversationState, modifier: Modifier = Modifier) {
    val model = controller.composer ?: return
    if (!s.canSend) return // a read-only chat has no controls, like its field
    val st by model.state.collectAsState()
    val c = BrainTheme.colors
    val busy = ConversationReducer.running(s)
    val comma = Locale.current.language == "it"
    val spend = st.total?.let { ComposerRules.money(it, comma) }
    Column(modifier.fillMaxWidth().padding(horizontal = 12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            @OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
            androidx.compose.foundation.layout.FlowRow(
                Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                if (st.hasPicker) ModelChip(st, enabled = !busy, onSelect = model::selectModel, secondOpinion = controller.secondOpinionModels(), onSecondOpinion = controller::askSecondOpinion)
                controller.secondOpinionModels().takeIf { it.isNotEmpty() }?.let { SecondOpinionChip(it, enabled = !busy, onPick = controller::askSecondOpinion) }
                if (st.options.isNotEmpty()) ThinkingChip(st, enabled = !busy, onSelect = model::setOption)
                DeepSearchChip(st.deepSearch, enabled = !busy, onToggle = model::setDeepSearch)
                if (spend != null) {
                    Text(stringResource(Res.string.chat_total, spend), style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1,
                        modifier = Modifier.align(Alignment.CenterVertically))
                }
            }
            s.context?.let { ctx -> ContextRing(ctx, st, spend, canCondense = !busy && s.canSend && s.conversation != null, onCondense = controller::condense) }
        }
        st.condenseFailure?.let { f ->
            Text(
                stringResource(when (f) {
                    CondenseFailure.NOTHING -> Res.string.chat_ctx_err_nothing
                    CondenseFailure.BUSY -> Res.string.chat_ctx_err_busy
                    CondenseFailure.READ_ONLY -> Res.string.chat_ctx_err_read_only
                    CondenseFailure.FAILED -> Res.string.chat_ctx_err_failed
                }),
                style = BrainType.bodySmall.copy(fontSize = 12.sp), color = c.rose,
                modifier = Modifier.clickable(onClick = model::dismissCondenseFailure).padding(horizontal = 4.dp),
            )
        }
    }
    st.confirm?.let { ask ->
        AlertDialog(
            onDismissRequest = model::dismissConfirm,
            title = { Text(stringResource(Res.string.chat_paid_title)) },
            text = { Text(stringResource(Res.string.chat_paid_text, ask.model.label.ifBlank { ask.model.id })) },
            confirmButton = { TextButton(onClick = { controller.confirmPaid() }) { Text(stringResource(Res.string.chat_paid_ok)) } },
            dismissButton = { TextButton(onClick = model::dismissConfirm) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
}

/** A pill like the Android composer's chips: filled when on, outlined otherwise. */
@Composable
internal fun Chip(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    description: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    icon: ImageVector? = null,
    trailing: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val fg = when { selected -> c.bg; enabled -> c.t1; else -> c.t3 }
    Row(
        modifier.height(34.dp).clip(CircleShape).background(if (selected) c.t1 else Color.Transparent)
            .border(BorderStroke(1.dp, if (selected) c.t1 else c.line2), CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { this.selected = selected; contentDescription = description }
            .padding(start = if (icon != null) 10.dp else 14.dp, end = if (trailing != null) 8.dp else 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (icon != null) Icon(icon, null, tint = fg, modifier = Modifier.size(17.dp))
        Text(label, style = BrainType.label.copy(fontSize = 12.5.sp), color = fg, maxLines = 1, overflow = TextOverflow.Ellipsis)
        trailing?.invoke()
    }
}

/** The model's own name without a trailing « - local» / « - API» (the coloured tag says it). */
internal fun plainModelName(m: CodeModelInfo): String =
    m.label.ifBlank { m.id }.replace(Regex("""\s[-–·]\s*(locale|local|api|telefono|phone|server)$""", RegexOption.IGNORE_CASE), "")

/** The compact coloured tag of where a model runs: server blue, API lilac. */
@Composable
internal fun ModelTag(loc: ModelLocation) {
    val (fg, bg) = when (loc) {
        ModelLocation.API -> BrainColors.Lilac to BrainColors.LilacContainer
        ModelLocation.SERVER -> Color(0xFF8DBBFF) to Color(0xFF16304F)
        ModelLocation.LOCAL -> BrainColors.Aqua to BrainColors.AquaContainer
    }
    val text = when (loc) {
        ModelLocation.API -> stringResource(Res.string.chat_tag_api)
        else -> stringResource(Res.string.chat_tag_server)
    }
    Text(text, style = BrainType.label.copy(fontSize = 11.sp), color = fg, maxLines = 1,
        modifier = Modifier.clip(CircleShape).background(bg).padding(horizontal = 8.dp, vertical = 2.dp))
}

@Composable
internal fun ModelRow(name: String, loc: ModelLocation, price: ModelPriceLabels? = null) {
    val where = stringResource(if (loc == ModelLocation.API) Res.string.chat_tag_api else Res.string.chat_tag_server)
    // the price sits under the name (one line, secondary); a screen reader gets one sentence instead of the pieces
    val a11y = if (price == null) Modifier else Modifier.clearAndSetSemantics { contentDescription = "$name, $where, ${price.detail}" }
    Row(a11y, verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f, fill = false)) {
            Text(name, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (price != null) ModelPriceLine(price)
        }
        Spacer(Modifier.width(8.dp))
        ModelTag(loc)
    }
}

@Composable
private fun ModelChip(
    st: ComposerState, enabled: Boolean, onSelect: (String?) -> Unit,
    /** SPEC 391: the API models a second opinion can be asked from (empty = no section) and the call. */
    secondOpinion: List<CodeModelInfo> = emptyList(), onSecondOpinion: (String) -> Unit = {},
) {
    var open by remember { mutableStateOf(false) }
    val comma = Locale.current.language == "it"
    val current = st.answering
    val title = stringResource(Res.string.chat_model_selector)
    val auto = stringResource(Res.string.chat_model_auto)
    val name = current?.let(::plainModelName) ?: stringResource(Res.string.chat_model_auto_short)
    Box {
        Chip(
            label = name, selected = false, onClick = { open = true }, enabled = enabled, icon = Icons.Rounded.Memory,
            modifier = Modifier.widthIn(max = 220.dp), description = "$title: ${current?.id ?: auto}",
            trailing = current?.let { { ModelTag(it.location()) } },
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            val default = st.defaultModel
            DropdownMenuItem(
                text = { if (default != null) ModelRow(plainModelName(default), default.location(), modelPriceLabels(default, comma)) else Text(auto) },
                leadingIcon = { RadioButton(selected = st.selected == null, onClick = null) },
                onClick = { open = false; onSelect(null) },
            )
            st.models.filter { it.id != default?.id }.forEach { m ->
                DropdownMenuItem(
                    text = { ModelRow(plainModelName(m), m.location(), modelPriceLabels(m, comma)) },
                    leadingIcon = { RadioButton(selected = st.selected == m.id, onClick = null) },
                    onClick = { open = false; onSelect(m.id) },
                )
            }
            // SPEC §193.2, §391: a second opinion from another API model, without changing this chat's model
            if (secondOpinion.isNotEmpty()) {
                androidx.compose.material3.HorizontalDivider()
                Text(stringResource(io.github.enricof64.eri.chatui.resources.Res.string.second_opinion_header), style = BrainType.meta,
                    color = BrainTheme.colors.t3, modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
                secondOpinion.forEach { m ->
                    DropdownMenuItem(
                        text = { ModelRow(plainModelName(m), m.location(), modelPriceLabels(m, comma)) },
                        leadingIcon = { Icon(Icons.Rounded.Lightbulb, null, Modifier.size(18.dp)) },
                        onClick = { open = false; onSecondOpinion(m.id) },
                    )
                }
            }
        }
    }
}

/** SPEC 441: a visible pill (like the web's «Secondo parere» select) listing the API models a second opinion can come from. */
@Composable
private fun SecondOpinionChip(models: List<CodeModelInfo>, enabled: Boolean, onPick: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val comma = Locale.current.language == "it"
    val label = stringResource(io.github.enricof64.eri.chatui.resources.Res.string.second_opinion_chip)
    val header = stringResource(io.github.enricof64.eri.chatui.resources.Res.string.second_opinion_header)
    Box {
        Chip(label = label, selected = false, onClick = { open = true }, enabled = enabled, icon = Icons.Rounded.Lightbulb,
            modifier = Modifier.widthIn(max = 200.dp), description = header)
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            Text(header, style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
            models.forEach { m ->
                DropdownMenuItem(
                    text = { ModelRow(plainModelName(m), m.location(), modelPriceLabels(m, comma)) },
                    leadingIcon = { Icon(Icons.Rounded.Lightbulb, null, Modifier.size(18.dp)) },
                    onClick = { open = false; onPick(m.id) },
                )
            }
        }
    }
}

@Composable
private fun levelName(level: String): String = when (level) {
    "low" -> stringResource(Res.string.chat_level_low)
    "medium" -> stringResource(Res.string.chat_level_medium)
    "high" -> stringResource(Res.string.chat_level_high)
    "xhigh" -> stringResource(Res.string.chat_level_xhigh)
    "max" -> stringResource(Res.string.chat_level_max)
    else -> level.replaceFirstChar { it.uppercase() }
}

/** «No reasoning», «Reason», «Reasoning · High»: the selector's words (a menu row says the level alone). */
@Composable
internal fun optionLabel(option: String, short: Boolean = false): String = when (option) {
    ModelThinking.OFF -> stringResource(Res.string.chat_reasoning_off)
    ModelThinking.ON -> stringResource(Res.string.chat_reasoning_on)
    else -> if (short) levelName(option) else stringResource(Res.string.chat_reasoning_level, levelName(option))
}

@Composable
private fun ThinkingChip(st: ComposerState, enabled: Boolean, onSelect: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val current = st.option ?: return
    val on = current != ModelThinking.OFF
    val label = optionLabel(current)
    val title = stringResource(Res.string.chat_reasoning_title)
    val hint = stringResource(Res.string.chat_reasoning_hint)
    val cost = stringResource(Res.string.chat_reasoning_cost_hint)
    val costly = st.api && st.options.any { ComposerRules.showCostHint(it, true) }
    Box {
        Chip(label, selected = on, onClick = { open = true }, enabled = enabled,
            icon = if (on) Icons.Rounded.Lightbulb else Icons.Outlined.LightbulbOutlined,
            description = "$title: $label. $hint" + if (ComposerRules.showCostHint(current, st.api)) " $cost" else "")
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            st.options.forEach { o ->
                DropdownMenuItem(
                    text = { Text(optionLabel(o, short = true)) },
                    leadingIcon = { RadioButton(selected = current == o, onClick = null) },
                    onClick = { open = false; onSelect(o) },
                )
            }
            if (costly) {
                Text(cost, style = BrainType.bodySmall.copy(fontSize = 12.sp), color = BrainTheme.colors.t2,
                    modifier = Modifier.widthIn(max = 260.dp).padding(horizontal = 16.dp, vertical = 8.dp))
            }
        }
    }
}

@Composable
private fun DeepSearchChip(on: Boolean, enabled: Boolean, onToggle: (Boolean) -> Unit) {
    val label = stringResource(Res.string.chat_deep_search)
    val hint = stringResource(Res.string.chat_deep_search_hint)
    Chip(label, selected = on, onClick = { onToggle(!on) }, enabled = enabled, icon = Icons.Rounded.TravelExplore, description = "$label. $hint")
}

/** The shared ring and its popover; «Condense now» is the action. */
@Composable
private fun ContextRing(ctx: ChatContext, st: ComposerState, spend: String?, canCondense: Boolean, onCondense: () -> Unit) {
    val pct = ctx.pct
    val pctText = ContextRingMath.percent(pct) + " %"
    val used = ContextRingMath.tokens(ctx.usedTokens)
    val window = ContextRingMath.tokens(ctx.windowTokens)
    val atText = (ctx.condenseAt * 100).toInt().toString() + " %"
    val extra = listOfNotNull(
        when {
            ctx.condensations == 1 -> stringResource(Res.string.chat_ctx_condensed_once)
            ctx.condensations > 1 -> stringResource(Res.string.chat_ctx_condensed_many, ctx.condensations.toString())
            else -> null
        },
        spend?.let { stringResource(Res.string.chat_total, it) },
    ).joinToString("\n").ifBlank { null }
    val labels = ContextRingLabels(
        usage = stringResource(if (ctx.estimated) Res.string.chat_ctx_usage_estimated else Res.string.chat_ctx_usage, used, window, pctText),
        note = if (ctx.auto) stringResource(Res.string.chat_ctx_auto, atText) else stringResource(Res.string.chat_ctx_auto_off),
        extra = extra,
        action = if (canCondense || st.condensing) stringResource(Res.string.chat_ctx_condense_now) else null,
        description = stringResource(Res.string.chat_ctx_description, pctText),
        title = stringResource(Res.string.chat_ctx_title),
    )
    ContextRingButton(
        percent = pct, labels = labels, actionEnabled = canCondense, onAction = onCondense,
        highFrom = (if (ctx.condenseAt in 0.01..1.0) ctx.condenseAt else ChatContext.DEFAULT_CONDENSE_AT) * 100,
        actionBusy = st.condensing, closeOnAction = false,
    )
}
