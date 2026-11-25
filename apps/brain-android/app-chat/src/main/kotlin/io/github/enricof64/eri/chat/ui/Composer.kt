package io.github.enricof64.eri.chat.ui

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Bitmap
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.outlined.Lightbulb as LightbulbOutlined
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.PhoneAndroid
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.TravelExplore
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.isShiftPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.core.net.toUri
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.voice.ComposerVoice
import io.github.enricof64.eri.chat.voice.DictationButton
import io.github.enricof64.eri.chat.voice.DictationErrors
import io.github.enricof64.eri.chat.voice.PrimaryAction
import io.github.enricof64.eri.chat.voice.rememberChatDictation
import io.github.enricof64.eri.chat.voice.rememberWithMic
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelLocation
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.conversation.ChatModels
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.EriOrb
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
import java.io.File
import java.util.UUID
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
    /** SPEC §123: the one reasoning selector's options (`off`, levels, `on`); empty = no selector. */
    reasoningOptions: List<String> = emptyList(),
    /** … the option in force for the next message … */
    reasoningOption: String? = null,
    /** … shown but disabled (older server, a model picked: the legacy toggle does not apply) … */
    reasoningLocked: Boolean = false,
    /** … and a pick. */
    onReasoningOption: (String) -> Unit = {},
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
    onSecondOpinion: ((String) -> Unit)? = null,
    /** The phone's own model, by name, offered as «Sul telefono» ([ChatModels.PHONE]); null = not downloaded/loadable: not offered. */
    localModel: String? = null,
    /** The default chat model (null = older server: show «Automatico»). */
    defaultModel: CodeModelInfo? = null,
    /** «Questa chat ≈ 0,05 $»: what the conversation cost on paid models; null = nothing to show. */
    chatTotal: String? = null,
    /** Starts the in-chat voice mode (the empty composer's button); null = not offered now. */
    onVoiceChat: (() -> Unit)? = null,
    /** «Deep Search» (SPEC §29.1): ON = the next message is sent as a deep research, then it turns off. */
    deepSearch: Boolean = false,
    onDeepSearch: (Boolean) -> Unit = {},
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
) {
    val context = LocalContext.current
    val resolver = context.contentResolver
    var input by rememberSaveable(editing?.id) { mutableStateOf(editing?.text ?: "") }
    var menu by remember { mutableStateOf(false) }
    var cameraUri by rememberSaveable { mutableStateOf<String?>(null) }
    val micDenied = stringResource(R.string.mic_denied)
    val noCamera = stringResource(Res.string.camera_unavailable)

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

    val pickPhotos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(5)) { uris ->
        onAttach(uris.map { describeUri(resolver, it) })
    }
    val pickFiles = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        onAttach(uris.map { describeUri(resolver, it) })
    }
    val takePhoto = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val u = cameraUri
        if (ok && u != null) onAttach(listOf(describeUri(resolver, u.toUri()).copy(mime = "image/jpeg")))
    }
    fun launchCamera() {
        val dir = File(context.cacheDir, "camera").apply { mkdirs() }
        val f = File(dir, "photo-${UUID.randomUUID()}.jpg")
        val uri = FileProvider.getUriForFile(context, context.packageName + ".files", f)
        cameraUri = uri.toString()
        runCatching { takePhoto.launch(uri) }.onFailure { onNotice(noCamera) }
    }
    // The merged manifest declares CAMERA (QR scanner), so the capture intent needs it granted.
    val cameraPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) launchCamera() else onNotice(noCamera)
    }
    // Dictation with our STT: the text goes INTO the field, never sent by itself.
    val dictation = rememberChatDictation { text -> input = DictationSession.insert(input, text) }
    val realDictating by dictation.state.collectAsStateWithLifecycle()
    val dictating = io.github.enricof64.eri.chat.voice.LocalDictationPreview.current ?: realDictating
    DictationErrors(dictation, dictating, onNotice)
    val withMic = rememberWithMic { onNotice(micDenied) }

    // ERI Code steers a running agent: with text in the field, «busy» does not block sending
    val blocked = busy && !(sendWhileBusy && (input.isNotBlank() || attachments.isNotEmpty()))

    fun submit() {
        if (blocked) return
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
                attachments.forEach { a -> AttachmentPreview(a, onRemove = { onRemoveAttachment(a.id) }) }
            }
        }
        Box(Modifier.fillMaxWidth().heightIn(min = 44.dp).padding(horizontal = 10.dp, vertical = 11.dp), contentAlignment = Alignment.CenterStart) {
            val hint = if (deepSearch && offlineLabel == null) stringResource(Res.string.deep_search_hint_input)
                else hint ?: stringResource(Res.string.input_hint, assistantName)
            if (input.isEmpty() && dictating.partial.isEmpty()) Text(hint, style = inputStyle, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            BasicTextField(
                value = input,
                onValueChange = { input = it },
                // SPEC §91: what is being said, tentative, after the text
                visualTransformation = io.github.enricof64.eri.chat.voice.tentativeDictation(dictating),
                textStyle = inputStyle.copy(color = c.t1),
                cursorBrush = SolidColor(c.t1),
                maxLines = 8,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Default),
                keyboardActions = KeyboardActions(),
                modifier = Modifier.fillMaxWidth().focusRequester(fieldFocus).semantics { contentDescription = hint }.onPreviewKeyEvent { e ->
                    // hardware keyboard: Enter sends, Shift+Enter goes to a new line
                    if (e.type == KeyEventType.KeyDown && e.key == Key.Enter && !e.isShiftPressed) { submit(); true } else false
                },
            )
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Box {
                ChatIconButton(Icons.Rounded.Add, stringResource(Res.string.attach), onClick = { menu = true }, size = 36.dp, iconSize = 20.dp,
                    outline = true, enabled = (!busy || sendWhileBusy) && attachments.size < 5 && offlineLabel == null)
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    DropdownMenuItem(text = { Text(stringResource(Res.string.attach_photos)) }, leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null) },
                        onClick = { menu = false; pickPhotos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) })
                    DropdownMenuItem(text = { Text(stringResource(Res.string.attach_camera)) }, leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null) },
                        onClick = {
                            menu = false
                            if (ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) launchCamera()
                            else cameraPermission.launch(Manifest.permission.CAMERA)
                        })
                    DropdownMenuItem(text = { Text(stringResource(Res.string.attach_files)) }, leadingIcon = { Icon(Icons.Rounded.AttachFile, null) },
                        onClick = { menu = false; pickFiles.launch(arrayOf("*/*")) })
                    onLinkFolder?.let { link ->
                        DropdownMenuItem(text = { Text(stringResource(Res.string.pf_link_folder)) },
                            leadingIcon = { Icon(Icons.Rounded.CreateNewFolder, null) },
                            onClick = { menu = false; link() })
                    }
                }
            }
            Row(Modifier.weight(1f).horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                leadingChips?.invoke()
                // on the phone (offline or picked) there is no research nor «Reason»: room for the model chip
                if (showDeepSearch && offlineLabel == null) DeepSearchChip(on = deepSearch && offlineLabel == null, enabled = offlineLabel == null && !busy, onToggle = onDeepSearch)
                if (reasoningOptions.isNotEmpty() && offlineLabel == null) {
                    ReasoningChip(reasoningOptions, reasoningOption, locked = reasoningLocked, enabled = !reasoningLocked,
                        onSelect = onReasoningOption)
                }
                // SPEC 441: a visible pill next to the model chip (the web's «Secondo parere» select); the menu section stays
                val apis = models.filter { it.paid && it.available }
                if (onSecondOpinion != null && apis.isNotEmpty() && offlineLabel == null) {
                    SecondOpinionChip(apis, enabled = !busy, onPick = onSecondOpinion)
                }
                if (models.isNotEmpty() || localModel != null || defaultModel != null) {
                    // offline the phone answers anyway (locked); picked on purpose it can be switched back
                    ModelSelector(models, selectedModel, localModel, defaultModel,
                        enabled = (offlineLabel == null || selectedModel == ChatModels.PHONE) && !busy, onSelect = onSelectModel,
                        onSecondOpinion = onSecondOpinion)
                }
                chatTotal?.let { Text(it, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1) }
            }
            contextRing?.invoke()
            val primary = ComposerVoice.primary(input, attachments.isNotEmpty(), blocked,
                voiceChatOffered = onVoiceChat != null && dictating.phase == DictationPhase.IDLE)
            // with something to send the send button replaces mic + orb (handoff «Composer»)
            if (primary.action != PrimaryAction.SEND || !primary.enabled || dictating.phase != DictationPhase.IDLE) {
                DictationButton(dictating, enabled = !busy || sendWhileBusy || dictating.phase != DictationPhase.IDLE,
                    onClick = { if (dictating.phase == DictationPhase.IDLE) withMic { dictation.toggle() } else dictation.toggle() })
            }
            when (primary.action) {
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
                PrimaryAction.SEND -> if (primary.enabled) RoundAction(Icons.Rounded.ArrowUpward, stringResource(Res.string.send), onClick = { submit() })
                    else RoundAction(Icons.Rounded.ArrowUpward, stringResource(Res.string.send), onClick = {}, enabled = false)
            }
        }
    }
}

/** The filled t1 round button of the composer (send, stop): 40 dp, bg icon. */
@Composable
private fun RoundAction(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: () -> Unit, enabled: Boolean = true) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(40.dp).clip(CircleShape).background(if (enabled) c.t1 else c.s2)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, Modifier.size(21.dp), tint = if (enabled) c.bg else c.t3) }
}

private val inputStyle = BrainType.body.copy(fontSize = 15.5.sp, lineHeight = 22.sp)

/**
 * «Deep Search» (SPEC §29.1): a visible on/off chip. ON (filled, «Deep Search
 * attiva») = the next message starts a cited deep research in the background;
 * it switches itself off once that message is sent.
 */
@Composable
private fun DeepSearchChip(on: Boolean, enabled: Boolean, onToggle: (Boolean) -> Unit) {
    val state = stringResource(if (on) R.string.reasoning_on else R.string.reasoning_off)
    val hint = stringResource(Res.string.deep_search_hint)
    val label = stringResource(Res.string.deep_search_toggle)
    ChatChip(label, selected = on, onClick = { onToggle(!on) }, enabled = enabled, icon = Icons.Rounded.TravelExplore,
        height = 34.dp, fontSize = 12.5.sp, description = "$label. $state. $hint")
}

/** One compact picker row: the model's own name and, right of it, a coloured tag of where it runs (SPEC §197). */
@Composable
internal fun ModelRow(name: String, loc: ModelLocation, price: ModelPriceLabels? = null) {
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
 * «Modello: Main 27B ▾»: the default model (by name), the registry's chat models, and the phone's model.
 * If defaultModel is null (older server), shows «Automatico» instead.
 */
@Composable
private fun ModelSelector(models: List<CodeModelInfo>, selected: String?, localModel: String?, defaultModel: CodeModelInfo?, enabled: Boolean, onSelect: (String?) -> Unit,
                          onSecondOpinion: ((String) -> Unit)? = null) {
    var open by remember { mutableStateOf(false) }
    val current = models.firstOrNull { it.id == selected }
    val phone = localModel != null && selected == ChatModels.PHONE
    val phoneLabel = localModel?.let { stringResource(Res.string.model_phone, it) }
    val selectorLabel = stringResource(Res.string.model_selector)
    val autoLabel = stringResource(Res.string.model_auto)
    val named = (current ?: defaultModel.takeIf { selected == null })?.let { it.label.ifBlank { it.id } }
    val chipLabel = (if (phone) phoneLabel else named) ?: stringResource(Res.string.model_auto_short)
    Box {
        // the REAL models of the server's registry (never a fixed list); nothing picked = the default model
        ChatChip(
            label = chipLabel,
            selected = false,
            onClick = { open = true },
            enabled = enabled,
            icon = if (phone) Icons.Rounded.PhoneAndroid else Icons.Rounded.Memory,
            height = 34.dp, fontSize = 12.5.sp,
            modifier = Modifier.widthIn(max = 200.dp),
            description = "$selectorLabel: ${if (phone) phoneLabel else current?.id ?: defaultModel?.id ?: autoLabel}",
            trailing = {
                ModelTag(when {
                    phone -> ModelLocation.LOCAL
                    current != null -> ChatModels.location(current)
                    defaultModel != null && selected == null -> ChatModels.location(defaultModel)
                    else -> ModelLocation.SERVER
                })
            },
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            // Default model or «Automatico» if older server: one compact line, name + location tag
            if (defaultModel != null) {
                DropdownMenuItem(
                    text = { ModelRow(defaultModel.label.ifBlank { defaultModel.id }, ChatModels.location(defaultModel), modelPriceLabels(defaultModel, decimalComma())) },
                    leadingIcon = { RadioButton(selected = selected == null, onClick = null) },
                    onClick = { open = false; onSelect(null) },
                )
            } else {
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.model_auto)) },
                    leadingIcon = { RadioButton(selected = selected == null, onClick = null) },
                    onClick = { open = false; onSelect(null) },
                )
            }
            // the phone's own model (ERI Brain's, the pill's): offline too, no server tools
            if (localModel != null) {
                DropdownMenuItem(
                    text = { ModelRow(localModel, ModelLocation.LOCAL) },
                    leadingIcon = { RadioButton(selected = phone, onClick = null) },
                    trailingIcon = { Icon(Icons.Rounded.PhoneAndroid, null, Modifier.size(18.dp)) },
                    onClick = { open = false; onSelect(ChatModels.PHONE) },
                )
            }
            models.forEach { m ->
                DropdownMenuItem(
                    enabled = m.available,
                    text = { ModelRow(m.label.ifBlank { m.id }, ChatModels.location(m), modelPriceLabels(m, decimalComma())) },
                    leadingIcon = { RadioButton(selected = selected == m.id, onClick = null, enabled = m.available) },
                    onClick = { open = false; onSelect(m.id) },
                )
            }
            // SPEC §193.2: a second opinion from another API model, without changing this chat's model
            val apis = models.filter { it.paid && it.available }
            if (onSecondOpinion != null && apis.isNotEmpty()) {
                androidx.compose.material3.HorizontalDivider()
                Text(stringResource(Res.string.second_opinion_header), style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
                apis.forEach { m ->
                    DropdownMenuItem(
                        text = { ModelRow(m.label.ifBlank { m.id }, ChatModels.location(m), modelPriceLabels(m, decimalComma())) },
                        leadingIcon = { Icon(Icons.Rounded.Lightbulb, null, Modifier.size(18.dp)) },
                        onClick = { open = false; onSecondOpinion(m.id) },
                    )
                }
            }
        }
    }
}

/** SPEC 441: «Secondo parere ▾», a pill listing the API models another opinion can come from (a paid confirmation follows). */
@Composable
private fun SecondOpinionChip(models: List<CodeModelInfo>, enabled: Boolean, onPick: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val label = stringResource(Res.string.second_opinion_chip)
    val header = stringResource(Res.string.second_opinion_header)
    Box {
        ChatChip(label = label, selected = false, onClick = { open = true }, enabled = enabled, icon = Icons.Rounded.Lightbulb,
            height = 34.dp, fontSize = 12.5.sp, modifier = Modifier.widthIn(max = 200.dp), description = header)
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            Text(header, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp))
            models.forEach { m ->
                DropdownMenuItem(
                    text = { ModelRow(m.label.ifBlank { m.id }, ChatModels.location(m), modelPriceLabels(m, decimalComma())) },
                    leadingIcon = { Icon(Icons.Rounded.Lightbulb, null, Modifier.size(18.dp)) },
                    onClick = { open = false; onPick(m.id) },
                )
            }
        }
    }
}

/**
 * SPEC §123: the one reasoning selector — «No ragionamento» or «Ragiona · Alto ▾».
 * The chip always says what the next message will do; the menu lists the model's
 * options in the server's order (off first, then the levels).
 */
@Composable
internal fun ReasoningChip(options: List<String>, selected: String?, locked: Boolean, enabled: Boolean, onSelect: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val current = selected?.takeIf { it in options } ?: options.first()
    val on = current != ModelThinking.OFF
    val label = reasoningOptionLabel(current)
    val title = stringResource(Res.string.reasoning_level)
    val hint = stringResource(if (locked) R.string.model_overrides_reasoning else R.string.reasoning_hint)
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
internal fun reasoningOptionLabel(option: String): String = when (option) {
    ModelThinking.OFF -> stringResource(Res.string.reasoning_selector_off)
    ModelThinking.ON -> stringResource(Res.string.reasoning_toggle)
    else -> stringResource(Res.string.reasoning_selector_on, levelName(option))
}

/** A menu entry: «No ragionamento», «Ragiona», or the level's name. */
@Composable
private fun optionName(option: String): String = when (option) {
    ModelThinking.OFF -> stringResource(Res.string.reasoning_selector_off)
    ModelThinking.ON -> stringResource(Res.string.reasoning_toggle)
    else -> levelName(option)
}

/** A level's name: the usual four translated, any other the server's own. */
@Composable
private fun levelName(level: String): String = when (level) {
    "low" -> stringResource(Res.string.reasoning_level_low)
    "medium" -> stringResource(Res.string.reasoning_level_medium)
    "high" -> stringResource(Res.string.reasoning_level_high)
    "xhigh" -> stringResource(Res.string.reasoning_level_xhigh)
    else -> level.replaceFirstChar { it.uppercase() }
}

@Composable
private fun AttachmentPreview(a: PendingAttachment, onRemove: () -> Unit) {
    val resolver = LocalContext.current.contentResolver
    val thumb by produceState<Bitmap?>(null, a.uri) { value = if (a.isImage) loadThumbnail(resolver, a.uri) else null }
    Box {
        Row(
            Modifier.clip(RoundedCornerShape(14.dp)).background(BrainTheme.colors.s2).padding(6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            val b = thumb
            if (b != null) {
                Image(b.asImageBitmap(), a.name, contentScale = ContentScale.Crop, modifier = Modifier.size(52.dp).clip(MaterialTheme.shapes.extraSmall))
            } else {
                Icon(Icons.Rounded.AttachFile, null, Modifier.size(20.dp), tint = BrainTheme.colors.t2)
                Spacer(Modifier.width(6.dp))
                Text(a.name, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 140.dp))
            }
            IconButton(onClick = onRemove, modifier = Modifier.size(28.dp)) {
                Icon(Icons.Rounded.Close, stringResource(Res.string.remove_attachment), Modifier.size(14.dp))
            }
        }
    }
}
