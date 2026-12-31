// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.outlined.Lightbulb as LightbulbOutlined
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.PhoneAndroid
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.TravelExplore
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import io.github.enricof64.eri.chat.voice.DictationInsertion
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.isShiftPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.voice.ComposerVoice
import io.github.enricof64.eri.chat.voice.DictationButton
import io.github.enricof64.eri.chat.voice.DictationErrors
import io.github.enricof64.eri.chat.voice.PrimaryAction
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.ReasoningOptionDetail
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.conversation.ChatModels
import io.github.enricof64.eri.chat.data.AttachmentLoad
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.conversation.allReady
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.rememberBrainHaptics
import io.github.enricof64.eri.ui.components.rememberReduceMotion
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.togetherWith
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import io.github.enricof64.eri.chatui.composer.ModelPriceLabels
import io.github.enricof64.eri.chatui.composer.ModelPriceLine
import io.github.enricof64.eri.chatui.composer.modelPriceLabels
import androidx.compose.ui.unit.sp
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * The composer: text, attachments (photos, files, camera), dictation with our
 * own speech-to-text (never the system recogniser), the "Reason" toggle, and
 * one button that is «voice chat» while the field is empty, «send» as soon as
 * there is something to send, «stop» while an answer is written.
 */
@Composable
fun Composer(
    assistantName: String,
    busy: Boolean,
    attachments: List<PendingAttachment>,
    editing: UiMessage?,
    /** SPEC §13.1: the early read of each file; the chip spins until READY and send waits for all of them. */
    attachmentLoads: Map<String, AttachmentLoad> = emptyMap(),
    /** SPEC §123: the one reasoning selector's options (`off`, levels, `on`); empty = no selector. */
    reasoningOptions: List<String> = emptyList(),
    /** … the option in force for the next message … */
    reasoningOption: String? = null,
    /** … shown but disabled (older server, a model picked: the legacy toggle does not apply) … */
    reasoningLocked: Boolean = false,
    /** SPEC §722: the level the model recommends; the model chip shows a mark only when the option in force differs. */
    reasoningRecommended: String? = null,
    /** The remembered level this model lacks (see ThinkingUi.replacedChoice): a one-line note says which one is used instead. */
    reasoningReplaced: String? = null,
    /** The model list could not be read and none was loaded yet: a disabled pill says so instead of the selector vanishing. */
    modelsUnavailable: Boolean = false,
    /** … and a pick. */
    onReasoningOption: (String) -> Unit = {},
    /** SPEC §842: the Style slider of the model picker (the server's stops, the one in force, the pick). */
    styleOptions: List<io.github.enricof64.eri.shared.history.StyleOption> = emptyList(),
    style: Int? = null,
    onStyle: (Int) -> Unit = {},
    onAttach: (List<PendingAttachment>) -> Unit,
    onRemoveAttachment: (String) -> Unit,
    onCancelEdit: () -> Unit,
    onSend: (String) -> Boolean,
    onStop: () -> Unit,
    onNotice: (String) -> Unit,
    /** Offline (SPEC §16.9): "Offline · local model" over the field; no attachments. */
    offlineLabel: String? = null,
    /** Text to put in the field once (shared by another app of the family), then [onDraftConsumed]. */
    draft: String? = null,
    onDraftConsumed: () -> Unit = {},
    /** «Collega cartella» in the "+" menu (SPEC §21.11); null = not offered. */
    onLinkFolder: (() -> Unit)? = null,
    /** The model selector (P3): registry chat models; empty = no selector. [selectedModel] null = the default model (no `model` sent). */
    models: List<CodeModelInfo> = emptyList(),
    selectedModel: String? = null,
    onSelectModel: (String?) -> Unit = {},
    /** SPEC §193.2: «Chiedi un secondo parere a …»; null = not offered (a new or offline chat). */
    onSecondOpinion: ((String, String) -> Unit)? = null,
    /** The phone's own model, by name, offered as «Sul telefono» ([ChatModels.PHONE]); null = not downloaded/loadable: not offered. */
    localModel: String? = null,
    /** The default chat model (null = older server: show «Automatico»). */
    defaultModel: CodeModelInfo? = null,
    /** What the chat surface does with the one model catalog (the server's `surface`): which parts of the picker apply. */
    surface: io.github.enricof64.eri.shared.history.PickerSurface = io.github.enricof64.eri.shared.history.PickerSurface.CHAT,
    /** The model list is a work space's (own keys only, SPEC §73.2): the picker says why no personal cloud model is there. */
    spaceScoped: Boolean = false,
    /** SPEC §73.3: the person's pinned cloud models (null = never customised) and the star of a picker row; null = no stars. */
    modelPins: List<String>? = null,
    onTogglePin: ((String) -> Unit)? = null,
    /** «Questa chat ≈ 0,05 $»: what the conversation cost on paid models; null = nothing to show. */
    chatTotal: String? = null,
    /** Starts the in-chat voice mode (the empty composer's button); null = not offered now. */
    onVoiceChat: (() -> Unit)? = null,
    /** «Deep Search» (SPEC §29.1): ON = the next message is sent as a deep research, then it turns off. */
    deepSearch: Boolean = false,
    onDeepSearch: (Boolean) -> Unit = {},
    /** «Genera immagine» (SPEC §712): what the server offers and the mode's state; the default offers nothing, so nothing is drawn. */
    imageMode: io.github.enricof64.eri.chat.conversation.ImageModeUi = io.github.enricof64.eri.chat.conversation.ImageModeUi(),
    onImageMode: (Boolean) -> Unit = {},
    onImageModel: (String) -> Unit = {},
    /** The context ring (SPEC §34.4), next to the selectors; null = hidden (nothing known yet). */
    contextRing: (@Composable () -> Unit)? = null,
    /** The state of the 44 dp voice orb (ERI thinking / speaking in this chat). */
    orbMode: OrbMode = OrbMode.IDLE,
    /** Where the chat answers: the orb shows «on the phone» off the server. */
    orbLink: ChatOrbLink = ChatOrbLink.SERVER,
    /** ERI Code (SPEC §91): chips at the start of the selectors' row (the permission mode); null = none. */
    leadingChips: (@Composable () -> Unit)? = null,
    /** The field's placeholder; null = «Chiedi a {assistantName}». */
    hint: String? = null,
    /** ERI Code: while an answer runs a typed message is sent (it steers); «stop» only with an empty field. */
    sendWhileBusy: Boolean = false,
    /** The «Deep Search» chip (not in ERI Code). */
    showDeepSearch: Boolean = true,
    /** SPEC §350: the message the next turn answers (chip with an X); null = none. */
    reply: io.github.enricof64.eri.shared.history.ReplyRef? = null,
    /** … in a WhatsApp conversation the chip says the reply is not sent on WhatsApp. */
    replyWhatsApp: Boolean = false,
    onCancelReply: () -> Unit = {},
    /** The «+» menu offers only what the platform can do (a simulator has no camera); all true on Android. */
    attachPhotos: Boolean = true,
    attachCamera: Boolean = true,
    attachFiles: Boolean = true,
    /** The mic next to the send button; false = the platform has no dictation. */
    showDictation: Boolean = true,
    /** Sentence capitalisation of the soft keyboard (iOS asks for it; Android keeps its own default). */
    capitalizeSentences: Boolean = false,
    /** Only the field and its buttons: no chips, no ring (iOS focus mode, SPEC §404.4). */
    compact: Boolean = false,
    /** SPEC §713: false = the field's text is NOT written to the state the system saves when the process is killed (a temporary chat). */
    saveInput: Boolean = true,
) {
    var input by (if (saveInput) rememberSaveable(editing?.id) { mutableStateOf(editing?.text ?: "") }
        else remember(editing?.id) { mutableStateOf(editing?.text ?: "") })
    var menu by remember { mutableStateOf(false) }
    // SPEC §722: the model picker (which screen is open), and the second opinion armed from the «+» menu (the model's id)
    var picker by remember { mutableStateOf<PickerScreen?>(null) }
    var secondModel by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(editing?.id) { if (editing != null) input = editing.text }
    // a draft (another app, the share sheet, the widget) also brings the keyboard up
    val fieldFocus = remember { androidx.compose.ui.focus.FocusRequester() }
    // SPEC §350.3: «Rispondi» moves the focus to the field
    LaunchedEffect(reply?.id) { if (reply != null) runCatching { fieldFocus.requestFocus() } }
    LaunchedEffect(draft) {
        if (draft != null) {
            input = draft
            onDraftConsumed()
            runCatching { fieldFocus.requestFocus() }
        }
    }

    // pickers, camera, permissions and dictation: the platform's (SPEC 513); the text goes INTO the field, never sent by itself
    // typing never hides the mic, and the dictation lands AT THE CURSOR (the end when the field has no focus), keeping what was typed
    var field by remember { mutableStateOf(TextFieldValue(input, TextRange(input.length))) }
    var fieldFocused by remember { mutableStateOf(false) }
    if (field.text != input) field = TextFieldValue(input, TextRange(input.length)) // set from outside (draft, edit, send, restore)
    val platform = LocalComposerPlatform.current.provide(onAttach, onNotice) { said ->
        val cur = field
        val ins = DictationInsertion.insert(cur.text, DictationInsertion.point(cur.text, cur.selection.start, cur.selection.end, fieldFocused), said)
        field = TextFieldValue(ins.text, TextRange(ins.cursor))
        input = ins.text
    }
    val realDictating = platform.dictationState()
    val dictating = io.github.enricof64.eri.chat.voice.LocalDictationPreview.current ?: realDictating
    DictationErrors(platform::clearDictationError, dictating, onNotice)
    val withMic = platform::withMic

    // ERI Code steers a running agent: with text in the field, «busy» does not block sending
    // SPEC §712: the entry of the «+» menu and the mode itself need a server that can draw, an online chat, and no files or edit in the field
    val imageEntry = imageMode.offered && offlineLabel == null && !compact && editing == null && (attachments.isEmpty() || imageMode.on)
    val imageOn = imageMode.on && imageEntry
    val blocked = busy && !(sendWhileBusy && (input.isNotBlank() || attachments.isNotEmpty()))
    val secondApis = models.filter { it.paid && it.available }
    val secondOffered = !imageOn && !compact && onSecondOpinion != null && secondApis.isNotEmpty() && offlineLabel == null
    val secondArmed = secondOffered && secondModel != null && secondApis.any { it.id == secondModel }
    // the options' wording is the model's own (SPEC §839): the picked model's list, else the default model's
    val activeReasoningDetails = (models.firstOrNull { it.id == selectedModel } ?: defaultModel)?.reasoningOptionsDetail.orEmpty()
    val deepOffered = !imageOn && !compact && showDeepSearch && offlineLabel == null

    val filesReady = attachmentLoads.allReady(attachments)
    val haptics = rememberBrainHaptics()
    fun submit() {
        if (blocked || !filesReady) return
        // an armed second opinion runs on send (it works on the chat's last turns); what was typed goes as its question; the paid confirmation follows
        if (secondArmed) { onSecondOpinion?.invoke(secondModel!!, input.trim()); secondModel = null; input = ""; return }
        if (onSend(input)) input = ""
    }

    val c = BrainTheme.colors
    val shape = RoundedCornerShape(26.dp)
    Column(
        Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 6.dp, bottom = 14.dp)
            .shadow(if (c.isDark) 14.dp else 10.dp, shape, ambientColor = Color.Black.copy(alpha = 0.4f), spotColor = Color.Black.copy(alpha = 0.4f))
            .clip(shape).background(c.s1).border(1.dp, c.line2, shape)
            .padding(start = 8.dp, end = 8.dp, top = 6.dp, bottom = 8.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (reasoningReplaced != null && reasoningOption != null) {
            Text(stringResource(Res.string.reasoning_replaced_note, optionName(reasoningReplaced, activeReasoningDetails), optionName(reasoningOption, activeReasoningDetails)),
                style = BrainType.label, color = c.t2, modifier = Modifier.padding(horizontal = 10.dp, vertical = 2.dp))
        }
        if (offlineLabel != null) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 10.dp, vertical = 2.dp)) {
                Icon(Icons.Rounded.CloudOff, null, Modifier.size(14.dp), tint = c.t2)
                Spacer(Modifier.width(Space.sm))
                Text(offlineLabel.uppercase(), style = BrainType.overline, color = c.t2)
            }
        }
        if (editing != null) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(start = 10.dp)) {
                Icon(Icons.Rounded.Edit, null, Modifier.size(14.dp), tint = c.t2)
                Spacer(Modifier.width(Space.sm))
                Text(stringResource(Res.string.editing_message), style = BrainType.label, color = c.t2, modifier = Modifier.weight(1f))
                ChatIconButton(Icons.Rounded.Close, stringResource(Res.string.cancel), onClick = { onCancelEdit(); input = "" },
                    size = 32.dp, iconSize = 16.dp, tint = c.t2)
            }
        }
        if (reply != null) ReplyChip(reply, assistantName, replyWhatsApp, onCancelReply)
        if (attachments.isNotEmpty()) {
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 4.dp, vertical = 2.dp), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                attachments.forEach { a -> AttachmentPreview(a, platform, attachmentLoads[a.id], onRemove = { onRemoveAttachment(a.id) }) }
            }
        }
        Box(Modifier.fillMaxWidth().heightIn(min = 44.dp).padding(horizontal = 10.dp, vertical = 11.dp), contentAlignment = Alignment.CenterStart) {
            val hint = if (imageOn) stringResource(Res.string.image_mode_hint_input)
                else if (secondArmed) stringResource(Res.string.second_opinion_hint_input)
                else if (deepSearch && offlineLabel == null) stringResource(Res.string.deep_search_hint_input)
                else hint ?: stringResource(Res.string.input_hint, io.github.enricof64.eri.shared.model.AssistantNames.isolate(assistantName))
            if (input.isEmpty() && dictating.partial.isEmpty()) Text(hint, style = inputStyle, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            BasicTextField(
                value = field,
                onValueChange = { field = it; input = it.text },
                // SPEC §91: what is being said, tentative, after the text
                visualTransformation = io.github.enricof64.eri.chat.voice.tentativeDictation(dictating, DictationInsertion.point(field.text, field.selection.start, field.selection.end, fieldFocused)),
                textStyle = inputStyle.copy(color = c.t1),
                cursorBrush = SolidColor(c.t1),
                maxLines = 8,
                keyboardOptions = KeyboardOptions(
                    capitalization = if (capitalizeSentences) KeyboardCapitalization.Sentences else KeyboardCapitalization.None,
                    imeAction = ImeAction.Default,
                ),
                keyboardActions = KeyboardActions(),
                modifier = Modifier.fillMaxWidth().focusRequester(fieldFocus).onFocusChanged { fieldFocused = it.isFocused }.semantics { contentDescription = hint }.onPreviewKeyEvent { e ->
                    // hardware keyboard: Enter sends, Shift+Enter goes to a new line
                    if (e.type == KeyEventType.KeyDown && e.key == Key.Enter && !e.isShiftPressed) { submit(); true } else false
                },
            )
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            if (attachPhotos || attachCamera || attachFiles || onLinkFolder != null || imageEntry || deepOffered || secondOffered) Box {
                ChatIconButton(Icons.Rounded.Add, stringResource(Res.string.attach), onClick = { menu = true }, size = 36.dp, iconSize = 20.dp,
                    outline = true, enabled = (!busy || sendWhileBusy) && attachments.size < 5 && offlineLabel == null)
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    // in image mode the message is a prompt: nothing to attach
                    if (attachPhotos && !imageOn) DropdownMenuItem(text = { Text(stringResource(Res.string.attach_photos)) }, leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null) },
                        onClick = { menu = false; platform.pickPhotos() })
                    if (attachCamera && !imageOn) DropdownMenuItem(text = { Text(stringResource(Res.string.attach_camera)) }, leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null) },
                        onClick = { menu = false; platform.takePhoto() })
                    if (attachFiles && !imageOn) DropdownMenuItem(text = { Text(stringResource(Res.string.attach_files)) }, leadingIcon = { Icon(Icons.Rounded.AttachFile, null) },
                        onClick = { menu = false; platform.pickFiles() })
                    onLinkFolder?.takeIf { !imageOn }?.let { link ->
                        DropdownMenuItem(text = { Text(stringResource(Res.string.pf_link_folder)) },
                            leadingIcon = { Icon(Icons.Rounded.CreateNewFolder, null) },
                            onClick = { menu = false; link() })
                    }
                    if (imageEntry) DropdownMenuItem(
                        text = { Text(stringResource(if (imageOn) Res.string.image_mode_remove else Res.string.image_mode_entry)) },
                        leadingIcon = { Icon(if (imageOn) Icons.Rounded.Close else Icons.Rounded.Image, null) },
                        onClick = { menu = false; secondModel = null; onImageMode(!imageOn) })
                    // SPEC §722: Deep Search and Second opinion live here; a pill shows only while one is on
                    if (deepOffered) DropdownMenuItem(
                        text = { Text(stringResource(Res.string.deep_search_toggle)) },
                        leadingIcon = { Icon(Icons.Rounded.TravelExplore, null) },
                        trailingIcon = { if (deepSearch) Icon(Icons.Rounded.Check, null) },
                        enabled = !busy,
                        onClick = { menu = false; if (!deepSearch) secondModel = null; onDeepSearch(!deepSearch) })
                    if (secondOffered) DropdownMenuItem(
                        text = { Text(stringResource(Res.string.second_opinion_chip)) },
                        leadingIcon = { Icon(Icons.Rounded.Lightbulb, null) },
                        trailingIcon = { if (secondArmed) Icon(Icons.Rounded.Check, null) else Icon(Icons.Rounded.ChevronRight, null) },
                        enabled = !busy,
                        onClick = { menu = false; picker = PickerScreen.SECOND })
                }
            }
            if (compact) Spacer(Modifier.weight(1f)) else {
                val chipScroll = rememberScrollState()
                Row(Modifier.weight(1f).scrollEdgeFade(chipScroll).horizontalScroll(chipScroll), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    leadingChips?.invoke()
                    if (imageOn) {
                        // SPEC §712: the picture is drawn by an image model: the chat's own selectors do not apply
                        ImageModeChip(onRemove = { onImageMode(false) })
                        ImageModelSelector(imageMode, enabled = !busy, onSelect = onImageModel)
                    }
                    if (!imageOn && deepOffered && deepSearch) {
                        val remove = stringResource(Res.string.deep_search_remove)
                        ChatChip(stringResource(Res.string.deep_search_toggle), selected = true, onClick = { onDeepSearch(false) }, icon = Icons.Rounded.TravelExplore,
                            height = 34.dp, fontSize = 12.5.sp, description = "${stringResource(Res.string.deep_search_hint)} $remove",
                            trailing = { Icon(Icons.Rounded.Close, null, Modifier.size(15.dp), tint = BrainTheme.colors.bg) })
                    }
                    if (secondArmed) {
                        val m = secondApis.first { it.id == secondModel }
                        val remove = stringResource(Res.string.second_opinion_remove)
                        ChatChip(stringResource(Res.string.second_opinion_pill, m.label.ifBlank { m.id }), selected = true, onClick = { picker = PickerScreen.SECOND },
                            icon = Icons.Rounded.Lightbulb, height = 48.dp, fontSize = 12.5.sp, modifier = Modifier.widthIn(max = 260.dp),
                            description = stringResource(Res.string.second_opinion_header),
                            trailing = {
                                Box(Modifier.size(48.dp).clip(CircleShape).clickable(role = Role.Button, onClickLabel = remove) { secondModel = null }
                                    .semantics { contentDescription = remove }, contentAlignment = Alignment.Center) {
                                    Icon(Icons.Rounded.Close, null, Modifier.size(15.dp), tint = BrainTheme.colors.bg)
                                }
                            })
                    }
                    if (!imageOn && (models.isNotEmpty() || localModel != null || defaultModel != null)) {
                        // offline the phone answers anyway (locked); picked on purpose it can be switched back
                        ModelSelector(models, selectedModel, localModel, defaultModel,
                            enabled = (offlineLabel == null || selectedModel == ChatModels.PHONE) && !busy,
                            thinkingState = pillThinkingState(reasoningOptions, reasoningOption),
                            reasoningDetails = activeReasoningDetails,
                            onOpen = { picker = PickerScreen.MODEL })
                    }
                    if (!imageOn && modelsUnavailable && models.isEmpty() && localModel == null && defaultModel == null) {
                        ModelSelector(models, selectedModel, localModel, defaultModel, enabled = false, thinkingState = null, onOpen = {},
                            fallbackName = stringResource(Res.string.model_unavailable))
                    }
                    chatTotal?.let { Text(it, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1) }
                }
                contextRing?.invoke()
            }
            val primary = ComposerVoice.primary(if (secondArmed) "·" else input, attachments.isNotEmpty(), blocked,
                voiceChatOffered = onVoiceChat != null && dictating.phase == DictationPhase.IDLE)
            // the mic stays next to send even with text (it only replaces the orb): dictation appends at the cursor
            if (ComposerVoice.micVisible(showDictation)) {
                DictationButton(dictating, enabled = !busy || sendWhileBusy || dictating.phase != DictationPhase.IDLE,
                    onClick = { if (dictating.phase == DictationPhase.IDLE) withMic { platform.toggleDictation() } else platform.toggleDictation() })
            }
            // the primary button morphs between orb (voice) and send (and stop): scale + fade, nothing under reduce-motion
            val morph = ComposerVoice.morphMs(rememberReduceMotion())
            var shownAction by remember { mutableStateOf(primary.action) }
            LaunchedEffect(primary.action) {
                if (ComposerVoice.morphTick(shownAction, primary.action)) haptics.tick()
                shownAction = primary.action
            }
            AnimatedContent(
                targetState = primary.action,
                modifier = Modifier.size(48.dp),
                contentAlignment = Alignment.Center,
                transitionSpec = {
                    (fadeIn(tween(morph)) + scaleIn(tween(morph), initialScale = 0.6f)) togetherWith
                        (fadeOut(tween(morph)) + scaleOut(tween(morph), targetScale = 0.6f))
                },
                label = "primaryMorph",
            ) { action ->
                when (action) {
                    PrimaryAction.STOP -> RoundAction(Icons.Rounded.Stop, stringResource(Res.string.stop_generation), onClick = onStop)
                    PrimaryAction.VOICE_CHAT -> {
                        val label = listOfNotNull(stringResource(Res.string.voice_chat), orbLinkDescription(orbLink)).joinToString(", ")
                        // the 44 dp orb IS the entry to the full-screen voice mode
                        Box(
                            Modifier.size(44.dp).clip(CircleShape)
                                .clickable(role = Role.Button, onClickLabel = label) { onVoiceChat?.let { start -> withMic(start) } }
                                .semantics { contentDescription = label },
                            contentAlignment = Alignment.Center,
                        ) { EriOrb(size = 44.dp, mode = orbMode, style = OrbStyle.ComposerButton, onDevice = orbLink.onDevice) }
                    }
                    PrimaryAction.SEND -> if (primary.enabled && filesReady) RoundAction(Icons.Rounded.ArrowUpward, stringResource(Res.string.send), onClick = { haptics.confirm(); submit() })
                        else RoundAction(Icons.Rounded.ArrowUpward, stringResource(Res.string.send), onClick = {}, enabled = false)
                }
            }
        }
    }
    picker?.let { start ->
        ModelPickerSheet(
            start = start, models = models, selected = selectedModel, localModel = localModel, defaultModel = defaultModel, spaceScoped = spaceScoped, pins = if (onTogglePin != null) (modelPins ?: emptyList()) else null, onTogglePin = onTogglePin,
            reasoningOptions = reasoningOptions, reasoningOption = reasoningOption, reasoningRecommended = reasoningRecommended,
            reasoningLocked = reasoningLocked, reasoningDetails = activeReasoningDetails, secondSelected = secondModel,
            onSelectModel = onSelectModel, onReasoningOption = onReasoningOption,
            styleOptions = styleOptions, style = style, onStyle = onStyle, surface = surface,
            onSecondPick = { id -> secondModel = id; if (deepSearch) onDeepSearch(false); if (imageOn) onImageMode(false) },
            onDismiss = { picker = null },
        )
    }
}

/** The filled t1 round button of the composer (send, stop): 40 dp circle inside a 48 dp hit box, bg icon. */
@Composable
private fun RoundAction(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: () -> Unit, enabled: Boolean = true) {
    val c = BrainTheme.colors
    val reduce = rememberReduceMotion()
    Box(
        Modifier.size(48.dp).clip(CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        Box(Modifier.size(40.dp).clip(CircleShape).background(if (enabled) c.t1 else c.s2), contentAlignment = Alignment.Center) {
            // send morphs into stop (and back) with a short cross-fade; nothing moves under reduce-motion
            AnimatedContent(icon, transitionSpec = { fadeIn(tween(if (reduce) 0 else 140)) togetherWith fadeOut(tween(if (reduce) 0 else 100)) }, label = "primaryIcon") { shown ->
                Icon(shown, null, Modifier.size(21.dp), tint = if (enabled) c.bg else c.t3)
            }
        }
    }
}

private val inputStyle = BrainType.body.copy(fontSize = 15.5.sp, lineHeight = 22.sp)

/**
 * «Genera immagine» (SPEC §712): the visible, removable chip of the image mode (filled, with an X). The next message is the
 * prompt of a picture; the mode turns itself off once it is sent.
 */
@Composable
private fun ImageModeChip(onRemove: () -> Unit) {
    val label = stringResource(Res.string.image_mode_chip)
    val remove = stringResource(Res.string.image_mode_remove)
    val hint = stringResource(Res.string.image_mode_hint)
    ChatChip(label, selected = true, onClick = onRemove, icon = Icons.Rounded.Image, height = 34.dp, fontSize = 12.5.sp,
        description = "$label. $hint $remove",
        trailing = { Icon(Icons.Rounded.Close, null, Modifier.size(15.dp), tint = BrainTheme.colors.bg) })
}

/**
 * The image mode's model selector: small like the chat's, the models the SERVER lists (never a fixed list), a paid one
 * says «a pagamento». With a single model it is a label (nothing to pick), still saying whether it costs.
 */
@Composable
private fun ImageModelSelector(mode: io.github.enricof64.eri.chat.conversation.ImageModeUi, enabled: Boolean, onSelect: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val current = mode.model ?: return
    val selector = stringResource(Res.string.image_model_selector)
    val paid = stringResource(Res.string.code_model_paid)
    Box {
        ChatChip(
            label = current.title, selected = false, onClick = { open = true }, enabled = enabled && mode.canPick,
            icon = Icons.Rounded.Memory, height = 34.dp, fontSize = 12.5.sp, modifier = Modifier.widthIn(max = 200.dp),
            description = "$selector: ${current.title}" + if (current.paid) ", $paid" else "",
            trailing = if (current.paid) ({ PaidBadge() }) else null,
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            mode.offer.models.forEach { m ->
                DropdownMenuItem(
                    text = {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(m.title, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                            if (m.paid) { Spacer(Modifier.width(Space.sm)); PaidBadge() }
                        }
                    },
                    leadingIcon = { RadioButton(selected = m.id == current.id, onClick = null) },
                    onClick = { open = false; onSelect(m.id) },
                )
            }
        }
    }
}

/**
 * The model chip (SPEC §722): the default model by name (or «Automatico»), its location tag and, for a model that can
 * reason, ALWAYS the thinking state: a dot and the level alone, «Off» / «Medium» (grey dot off, amber on; «Thinking: …» only for screen readers).
 * [thinkingState] is the option in force (see [pillThinkingState]); null = the model does not think, nothing shown.
 * Opens the model picker.
 */
@Composable
internal fun ModelSelector(models: List<CodeModelInfo>, selected: String?, localModel: String?, defaultModel: CodeModelInfo?, enabled: Boolean,
                          thinkingState: String?, onOpen: () -> Unit, reasoningDetails: List<ReasoningOptionDetail> = emptyList(),
                          /** ERI Code: the name and tag of a model that is not (or no longer) in [models], or the «None» of an empty choice. */
                          fallbackName: String? = null, fallbackLocation: ModelLocation? = null) {
    val current = models.firstOrNull { it.id == selected }
    val phone = localModel != null && selected == ChatModels.PHONE
    val phoneLabel = localModel?.let { stringResource(Res.string.model_phone, it) }
    val selectorLabel = stringResource(Res.string.model_selector)
    val autoLabel = stringResource(Res.string.model_auto)
    val named = (current ?: defaultModel.takeIf { selected == null })?.let { it.label.ifBlank { it.id } }
    val chipLabel = (if (phone) phoneLabel else named) ?: fallbackName ?: stringResource(Res.string.model_auto_short)
    val mark = thinkingState?.let { optionName(it, reasoningDetails) }
    val c = BrainTheme.colors
    ChatChip(
        label = chipLabel,
        selected = false,
        onClick = onOpen,
        enabled = enabled,
        icon = if (phone) Icons.Rounded.PhoneAndroid else Icons.Rounded.Memory,
        height = 34.dp, fontSize = 12.5.sp,
        modifier = Modifier.widthIn(max = 260.dp),
        description = "$selectorLabel: ${if (phone) phoneLabel else current?.id ?: defaultModel?.id ?: fallbackName ?: autoLabel}" + (mark?.let { ", ${stringResource(Res.string.pill_thinking, it)}" } ?: ""),
        trailing = {
            val tag = when {
                phone -> ModelLocation.LOCAL
                current != null -> ChatModels.location(current)
                defaultModel != null && selected == null -> ChatModels.location(defaultModel)
                fallbackLocation != null -> fallbackLocation
                // a named empty choice («None») is no model: no tag
                fallbackName != null -> null
                else -> ModelLocation.SERVER
            }
            if (tag != null) ModelTag(tag)
            if (mark != null) {
                Spacer(Modifier.width(6.dp))
                Box(Modifier.size(6.dp).clip(CircleShape).background(if (thinkingState == ModelThinking.OFF) c.t3 else BrainTheme.colors.amber))
                Spacer(Modifier.width(4.dp))
                Text(mark, style = BrainType.label.copy(fontSize = 11.sp), color = c.t2, maxLines = 1)
            }
        },
    )
}

@Composable
private fun AttachmentPreview(a: PendingAttachment, platform: ComposerPlatform, load: AttachmentLoad?, onRemove: () -> Unit) {
    val thumb by produceState<ImageBitmap?>(a.thumb, a.uri) { value = if (a.isImage) a.thumb ?: platform.thumbnail(a) else null }
    Box {
        Row(
            Modifier.clip(RoundedCornerShape(14.dp)).background(BrainTheme.colors.s2).padding(6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            val b = thumb
            if (b != null) {
                Image(b, a.name, contentScale = ContentScale.Crop, modifier = Modifier.size(52.dp).clip(MaterialTheme.shapes.extraSmall))
            } else {
                Icon(Icons.Rounded.AttachFile, null, Modifier.size(20.dp), tint = BrainTheme.colors.t2)
                Spacer(Modifier.width(6.dp))
                Text(a.name, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 140.dp))
            }
            when (load) {
                AttachmentLoad.READING -> CircularProgressIndicator(Modifier.padding(horizontal = 4.dp).size(18.dp), strokeWidth = 2.dp, color = BrainTheme.colors.t2)
                AttachmentLoad.FAILED -> Icon(Icons.Rounded.ErrorOutline, stringResource(Res.string.chat_attach_failed), Modifier.padding(horizontal = 4.dp).size(18.dp), tint = MaterialTheme.colorScheme.error)
                else -> Unit
            }
            IconButton(onClick = onRemove, modifier = Modifier.size(48.dp)) { // 48 dp hit box around the 14 dp glyph
                Icon(Icons.Rounded.Close, stringResource(Res.string.remove_attachment), Modifier.size(14.dp))
            }
        }
    }
}

/** A soft fade on each edge that has more to scroll to: a chip cut by the row's edge reads as «there is more», not as clipped. */
private fun Modifier.scrollEdgeFade(scroll: androidx.compose.foundation.ScrollState): Modifier = this
    .graphicsLayer { compositingStrategy = androidx.compose.ui.graphics.CompositingStrategy.Offscreen }
    .drawWithContent {
        drawContent()
        val w = 20.dp.toPx().coerceAtMost(size.width / 2)
        if (scroll.canScrollBackward) drawRect(
            brush = androidx.compose.ui.graphics.Brush.horizontalGradient(listOf(Color.Transparent, Color.Black), startX = 0f, endX = w),
            topLeft = androidx.compose.ui.geometry.Offset.Zero, size = androidx.compose.ui.geometry.Size(w, size.height),
            blendMode = androidx.compose.ui.graphics.BlendMode.DstIn)
        if (scroll.canScrollForward) drawRect(
            brush = androidx.compose.ui.graphics.Brush.horizontalGradient(listOf(Color.Black, Color.Transparent), startX = size.width - w, endX = size.width),
            topLeft = androidx.compose.ui.geometry.Offset(size.width - w, 0f), size = androidx.compose.ui.geometry.Size(w, size.height),
            blendMode = androidx.compose.ui.graphics.BlendMode.DstIn)
    }
