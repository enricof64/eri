package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.CallSplit
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.code.CodeModelChoice
import io.github.enricof64.eri.chatui.composer.AttachmentNotice
import io.github.enricof64.eri.chatui.composer.Chip
import io.github.enricof64.eri.chatui.composer.ModelRow
import io.github.enricof64.eri.chatui.composer.ModelTag
import io.github.enricof64.eri.chatui.composer.modelPriceLabels
import androidx.compose.ui.text.intl.Locale
import io.github.enricof64.eri.chatui.composer.PickKind
import io.github.enricof64.eri.chatui.composer.optionLabel
import io.github.enricof64.eri.chatui.composer.plainModelName
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/** Above the field: the model and its reasoning (changeable between prompts, as in ERI Chat) and where the session works (branch / direct). */
@Composable
internal fun CodeChips(controller: CodeController, o: OpenCode) {
    val cur = o.currentModel
    val models = CodeModelChoice.forRole(o.models, "executor")
    val info = o.session.modelInfo
    val name = o.models.firstOrNull { it.id == cur.model }?.let(::plainModelName) ?: info?.label?.ifBlank { null } ?: o.session.model
    val branch = o.session.branch
    val mode = o.session.mode
    if (name == null && branch == null) return
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = Space.md, vertical = Space.xs),
        horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) {
        ModeMenu(controller, o)
        if (name != null) ModelMenu(controller, o, name, models)
        val options = CodeModelChoice.options(o.models, cur.model)
        if (options.isNotEmpty() && cur.reasoning != null) ReasoningMenu(controller, o, cur.reasoning!!, options)
        val where = stringResource(when (mode) {
            "direct" -> Res.string.codeui_mode_direct
            "new" -> Res.string.codeui_mode_new
            "clone" -> Res.string.codeui_mode_clone
            else -> Res.string.codeui_mode_worktree
        })
        Chip(listOfNotNull(where, branch).joinToString(" · "), selected = false, onClick = {}, enabled = false, icon = Icons.Rounded.CallSplit,
            description = where, modifier = Modifier.widthIn(max = 260.dp))
    }
}

/**
 * «Mode: Classic ▾»: Classic, Plan, Semi-auto, Full-auto (SPEC 25, same calls as Android). A looser mode asks to confirm; Full-auto then
 * waits for the approval on the phone; a project without OpenSpec asks before creating `openspec/` for Plan.
 */
@Composable
private fun ModeMenu(controller: CodeController, o: OpenCode) {
    var open by remember { mutableStateOf(false) }
    var confirm by remember(o.session.id) { mutableStateOf<String?>(null) }
    val current = o.codeMode
    val label = stringResource(Res.string.codeui_mode_chip, modeLabel(current))
    Box {
        Chip(label, selected = false, onClick = { open = true }, enabled = o.busy == null && !o.closed, icon = Icons.Rounded.Tune,
            description = label, modifier = Modifier.widthIn(max = 220.dp))
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            o.codeModes.forEach { m ->
                DropdownMenuItem(
                    text = {
                        androidx.compose.foundation.layout.Column {
                            Text(modeLabel(m))
                            Text(stringResource(when (m) {
                                io.github.enricof64.eri.chat.code.CodeMode.PLAN -> Res.string.codeui_mode_plan_help
                                io.github.enricof64.eri.chat.code.CodeMode.SEMI_AUTO -> Res.string.codeui_mode_semi_auto_help
                                io.github.enricof64.eri.chat.code.CodeMode.FULL_AUTO -> Res.string.codeui_mode_full_auto_help
                                else -> Res.string.codeui_mode_classic_help
                            }), style = BrainType.meta, color = BrainTheme.colors.t3)
                        }
                    },
                    leadingIcon = { RadioButton(selected = current == m, onClick = null) },
                    onClick = {
                        open = false
                        if (m == current) return@DropdownMenuItem
                        if (io.github.enricof64.eri.chat.code.CodeMode.needsConfirm(current, m)) confirm = m else controller.changeMode(m)
                    },
                )
            }
        }
    }
    confirm?.let { target ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text(stringResource(Res.string.codeui_mode_confirm_title, modeLabel(target))) },
            text = { Text(stringResource(if (target == io.github.enricof64.eri.chat.code.CodeMode.FULL_AUTO) Res.string.codeui_full_auto_phone_note else Res.string.codeui_mode_semi_auto_help)) },
            confirmButton = { TextButton(onClick = { confirm = null; controller.changeMode(target, confirmed = true) }) { Text(stringResource(Res.string.codeui_mode_confirm_ok)) } },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
    o.modeConsent?.let { target ->
        AlertDialog(
            onDismissRequest = controller::cancelModeConsent,
            title = { Text(stringResource(Res.string.codeui_mode_consent_title)) },
            text = { Text(stringResource(Res.string.codeui_mode_consent_text, modeLabel(target))) },
            confirmButton = { TextButton(onClick = controller::confirmModeConsent) { Text(stringResource(Res.string.codeui_mode_consent_ok)) } },
            dismissButton = { TextButton(onClick = controller::cancelModeConsent) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
}

@Composable
private fun ModelMenu(controller: CodeController, o: OpenCode, name: String, models: List<io.github.enricof64.eri.shared.history.CodeModelInfo>) {
    var open by remember { mutableStateOf(false) }
    val title = stringResource(Res.string.chat_model_selector)
    val cur = o.currentModel
    val loc = o.session.modelInfo?.let { CodeModelChoice.location(it) }
    val enabled = o.canChangeModel && models.isNotEmpty()
    Box {
        Chip(name, selected = false, onClick = { open = true }, enabled = enabled, icon = Icons.Rounded.Memory, description = "$title: $name",
            modifier = Modifier.widthIn(max = 240.dp), trailing = loc?.let { l -> { ModelTag(l) } })
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            models.forEach { m ->
                DropdownMenuItem(
                    text = { ModelRow(plainModelName(m), CodeModelChoice.location(m), modelPriceLabels(m, Locale.current.language == "it")) },
                    leadingIcon = { RadioButton(selected = cur.model == m.id, onClick = null) },
                    enabled = m.available,
                    onClick = { open = false; controller.changeModel(m.id) },
                )
            }
        }
    }
    o.paidSwitch?.let { m ->
        AlertDialog(
            onDismissRequest = controller::cancelPaidSwitch,
            title = { Text(stringResource(Res.string.chat_paid_title)) },
            text = { Text(stringResource(Res.string.chat_paid_text, plainModelName(m))) },
            confirmButton = { TextButton(onClick = controller::confirmPaidSwitch) { Text(stringResource(Res.string.chat_paid_ok)) } },
            dismissButton = { TextButton(onClick = controller::cancelPaidSwitch) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
}

@Composable
private fun ReasoningMenu(controller: CodeController, o: OpenCode, current: String, options: List<String>) {
    var open by remember { mutableStateOf(false) }
    val on = current != ModelThinking.OFF
    val label = optionLabel(current)
    val title = stringResource(Res.string.chat_reasoning_title)
    Box {
        Chip(label, selected = on, onClick = { open = true }, enabled = o.canChangeModel, icon = Icons.Rounded.Lightbulb, description = "$title: $label")
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { opt ->
                DropdownMenuItem(
                    text = { Text(optionLabel(opt, short = true)) },
                    leadingIcon = { RadioButton(selected = current == opt, onClick = null) },
                    onClick = { open = false; controller.changeReasoning(opt) },
                )
            }
        }
    }
}

/** The «+» of the Code composer: photo library, camera (when there is one), files: they go into the session's `.uploads/`. */
@Composable
internal fun CodeAttachButton(controller: CodeController, enabled: Boolean) {
    val tools = controller.tools ?: return
    if (!(tools.canPickPhotos || tools.canTakePhoto || tools.canPickFiles)) return
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val label = stringResource(Res.string.chat_attach)
    Box {
        Box(
            Modifier.size(44.dp).clip(CircleShape).background(c.s2).border(BorderStroke(1.dp, c.line), CircleShape)
                .clickable(enabled = enabled) { open = true }.semantics { contentDescription = label },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Rounded.Add, null, tint = if (enabled) c.t2 else c.t3, modifier = Modifier.size(22.dp)) }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            if (tools.canPickPhotos) DropdownMenuItem(
                text = { Text(stringResource(Res.string.chat_attach_photos)) }, leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null) },
                onClick = { open = false; controller.pick(PickKind.PHOTOS) },
            )
            if (tools.canTakePhoto) DropdownMenuItem(
                text = { Text(stringResource(Res.string.chat_attach_camera)) }, leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null) },
                onClick = { open = false; controller.pick(PickKind.CAMERA) },
            )
            if (tools.canPickFiles) DropdownMenuItem(
                text = { Text(stringResource(Res.string.chat_attach_files)) }, leadingIcon = { Icon(Icons.Rounded.AttachFile, null) },
                onClick = { open = false; controller.pick(PickKind.FILES) },
            )
        }
    }
}

/** The one-line notice of the last pick that did not go through. */
@Composable
internal fun CodeAttachNotice(controller: CodeController) {
    var notice by remember { mutableStateOf<AttachmentNotice?>(null) }
    LaunchedEffect(controller) { controller.attachNotices.collect { notice = it } }
    LaunchedEffect(notice) { if (notice != null) { delay(5000); notice = null } }
    val n = notice ?: return
    Text(
        stringResource(when (n) {
            AttachmentNotice.TOO_MANY -> Res.string.chat_attach_too_many
            AttachmentNotice.TOO_BIG -> Res.string.chat_attach_too_big
            AttachmentNotice.CAMERA_DENIED -> Res.string.chat_attach_camera_denied
            else -> Res.string.chat_attach_failed
        }),
        style = BrainType.bodySmall, color = BrainTheme.colors.rose,
        modifier = Modifier.fillMaxWidth().clickable { notice = null }.padding(horizontal = Space.md + 4.dp, vertical = Space.xs),
    )
}
