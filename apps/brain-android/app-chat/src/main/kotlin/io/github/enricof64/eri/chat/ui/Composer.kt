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
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.unit.sp
import java.io.File
import java.util.UUID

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
    reasoning: Boolean,
    reasoningAvailable: Boolean,
    onReasoning: (Boolean) -> Unit,
    reasoningLocked: Boolean = false,
    reasoningLevels: List<String> = emptyList(),
    reasoningLevel: String? = null,
    onReasoningLevel: (String) -> Unit = {},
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
    /** The phone's own model, by name, offered as «Sul telefono» ([ChatModels.PHONE]); null = not downloaded/loadable: not offered. */
    localModel: String? = null,
    /** The default chat model (null = older server: show «Automatico»). */
    defaultModel: CodeModelInfo? = null,
    /** The model always thinks: no «Ragiona» toggle, only the level chip. */
    reasoningAlwaysOn: Boolean = false,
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
) {
    val context = LocalContext.current
    val resolver = context.contentResolver
    var input by rememberSaveable(editing?.id) { mutableStateOf(editing?.text ?: "") }
    var menu by remember { mutableStateOf(false) }
    var cameraUri by rememberSaveable { mutableStateOf<String?>(null) }
    val micDenied = stringResource(R.string.mic_denied)
    val noCamera = stringResource(R.string.camera_unavailable)

    LaunchedEffect(editing?.id) { if (editing != null) input = editing.text }
    // a draft (another app, the share sheet, the widget) also brings the keyboard up
    val fieldFocus = remember { androidx.compose.ui.focus.FocusRequester() }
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
                Text(stringResource(R.string.editing_message), style = BrainType.label, color = c.t2, modifier = Modifier.weight(1f))
                ChatIconButton(Icons.Rounded.Close, stringResource(R.string.cancel), onClick = { onCancelEdit(); input = "" },
                    size = 32.dp, iconSize = 16.dp, tint = c.t2)
            }
        }
        if (attachments.isNotEmpty()) {
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 4.dp, vertical = 2.dp), horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                attachments.forEach { a -> AttachmentPreview(a, onRemove = { onRemoveAttachment(a.id) }) }
            }
        }
        Box(Modifier.fillMaxWidth().heightIn(min = 44.dp).padding(horizontal = 10.dp, vertical = 11.dp), contentAlignment = Alignment.CenterStart) {
            val hint = if (deepSearch && offlineLabel == null) stringResource(R.string.deep_search_hint_input)
                else hint ?: stringResource(R.string.input_hint, assistantName)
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
                ChatIconButton(Icons.Rounded.Add, stringResource(R.string.attach), onClick = { menu = true }, size = 36.dp, iconSize = 20.dp,
                    outline = true, enabled = (!busy || sendWhileBusy) && attachments.size < 5 && offlineLabel == null)
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    DropdownMenuItem(text = { Text(stringResource(R.string.attach_photos)) }, leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null) },
                        onClick = { menu = false; pickPhotos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) })
                    DropdownMenuItem(text = { Text(stringResource(R.string.attach_camera)) }, leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null) },
                        onClick = {
                            menu = false
                            if (ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) launchCamera()
                            else cameraPermission.launch(Manifest.permission.CAMERA)
                        })
                    DropdownMenuItem(text = { Text(stringResource(R.string.attach_files)) }, leadingIcon = { Icon(Icons.Rounded.AttachFile, null) },
                        onClick = { menu = false; pickFiles.launch(arrayOf("*/*")) })
                    onLinkFolder?.let { link ->
                        DropdownMenuItem(text = { Text(stringResource(R.string.pf_link_folder)) },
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
                if (reasoningAvailable && !reasoningAlwaysOn && offlineLabel == null) {
                    val state = stringResource(if (reasoning) R.string.reasoning_on else R.string.reasoning_off)
                    val hint = stringResource(if (reasoningLocked) R.string.model_overrides_reasoning else R.string.reasoning_hint)
                    val label = stringResource(R.string.reasoning_toggle)
                    ChatChip(
                        label = label,
                        selected = reasoning && !reasoningLocked,
                        onClick = { onReasoning(!reasoning) },
                        enabled = offlineLabel == null && !reasoningLocked,
                        icon = if (reasoning) Icons.Rounded.Lightbulb else Icons.Outlined.LightbulbOutlined,
                        height = 34.dp, fontSize = 12.5.sp,
                        description = "$label. $state. $hint",
                    )
                }
                if ((reasoning || reasoningAlwaysOn) && !reasoningLocked && reasoningLevels.isNotEmpty() && offlineLabel == null) {
                    ReasoningLevelChip(reasoningLevels, reasoningLevel, enabled = !busy, onSelect = onReasoningLevel)
                }
                if (models.isNotEmpty() || localModel != null || defaultModel != null) {
                    // offline the phone answers anyway (locked); picked on purpose it can be switched back
                    ModelSelector(models, selectedModel, localModel, defaultModel,
                        enabled = (offlineLabel == null || selectedModel == ChatModels.PHONE) && !busy, onSelect = onSelectModel)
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
                PrimaryAction.STOP -> RoundAction(Icons.Rounded.Stop, stringResource(R.string.stop_generation), onClick = onStop)
                PrimaryAction.VOICE_CHAT -> {
                    val label = listOfNotNull(stringResource(R.string.voice_chat), orbLinkDescription(orbLink)).joinToString(", ")
                    // the 44 dp orb IS the entry to the full-screen voice mode
                    Box(
                        Modifier.size(44.dp).clip(CircleShape)
                            .clickable(role = Role.Button, onClickLabel = label) { onVoiceChat?.let { start -> withMic(start) } }
                            .semantics { contentDescription = label },
                        contentAlignment = Alignment.Center,
                    ) { EriOrb(size = 44.dp, mode = orbMode, style = OrbStyle.ComposerButton, onDevice = orbLink.onDevice) }
                }
                PrimaryAction.SEND -> if (primary.enabled) RoundAction(Icons.Rounded.ArrowUpward, stringResource(R.string.send), onClick = { submit() })
                    else RoundAction(Icons.Rounded.ArrowUpward, stringResource(R.string.send), onClick = {}, enabled = false)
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
    val hint = stringResource(R.string.deep_search_hint)
    val label = stringResource(R.string.deep_search_toggle)
    ChatChip(label, selected = on, onClick = { onToggle(!on) }, enabled = enabled, icon = Icons.Rounded.TravelExplore,
        height = 34.dp, fontSize = 12.5.sp, description = "$label. $state. $hint")
}

/**
 * «Modello: Main 27B ▾»: the default model (by name), the registry's chat models, and the phone's model.
 * If defaultModel is null (older server), shows «Automatico» instead.
 */
@Composable
private fun ModelSelector(models: List<CodeModelInfo>, selected: String?, localModel: String?, defaultModel: CodeModelInfo?, enabled: Boolean, onSelect: (String?) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val current = models.firstOrNull { it.id == selected }
    val phone = localModel != null && selected == ChatModels.PHONE
    val phoneLabel = localModel?.let { stringResource(R.string.model_phone, it) }
    val selectorLabel = stringResource(R.string.model_selector)
    val autoLabel = stringResource(R.string.model_auto)
    val chipLabel = if (phone) phoneLabel
        else current?.label?.ifBlank { current.id }
        ?: defaultModel?.label?.ifBlank { defaultModel.id }
        ?: stringResource(R.string.model_auto_short)
    Box {
        // the REAL models of the server's registry (never a fixed list); nothing picked = the default model
        ChatChip(
            label = chipLabel!!,
            selected = false,
            onClick = { open = true },
            enabled = enabled,
            icon = if (phone) Icons.Rounded.PhoneAndroid else Icons.Rounded.Memory,
            height = 34.dp, fontSize = 12.5.sp,
            modifier = Modifier.widthIn(max = 200.dp),
            description = "$selectorLabel: ${if (phone) phoneLabel else current?.id ?: defaultModel?.id ?: autoLabel}",
            trailing = if (current?.paid == true) { { PaidBadge() } } else null,
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            // Default model or «Automatico» if older server
            if (defaultModel != null) {
                DropdownMenuItem(
                    text = {
                        Column {
                            Text(defaultModel.label.ifBlank { defaultModel.id })
                            Text(
                                buildString {
                                    append(stringResource(R.string.model_default_detail))
                                    if (defaultModel.vision) {
                                        append(" · ")
                                        append(stringResource(R.string.model_vision))
                                    }
                                },
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    },
                    leadingIcon = { RadioButton(selected = selected == null, onClick = null) },
                    onClick = { open = false; onSelect(null) },
                )
            } else {
                DropdownMenuItem(
                    text = {
                        Column {
                            Text(stringResource(R.string.model_auto))
                            Text(stringResource(R.string.model_auto_help), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    },
                    leadingIcon = { RadioButton(selected = selected == null, onClick = null) },
                    onClick = { open = false; onSelect(null) },
                )
            }
            // the phone's own model (ERI Brain's, the pill's): offline too, no server tools
            if (phoneLabel != null) {
                DropdownMenuItem(
                    text = {
                        Column {
                            Text(phoneLabel, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(stringResource(R.string.model_phone_help), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    },
                    leadingIcon = { RadioButton(selected = phone, onClick = null) },
                    trailingIcon = { Icon(Icons.Rounded.PhoneAndroid, null, Modifier.size(18.dp)) },
                    onClick = { open = false; onSelect(ChatModels.PHONE) },
                )
            }
            models.forEach { m ->
                DropdownMenuItem(
                    enabled = m.available,
                    text = {
                        Column {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(m.label.ifBlank { m.id }, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                                if (m.paid) { Spacer(Modifier.width(Space.sm)); PaidBadge() }
                            }
                            val subtitle = buildString {
                                append(modelDetail(m.copy(label = "", paid = false)))
                                if (ChatModels.isLocalServer(m)) {
                                    if (isNotEmpty()) append(" · ")
                                    append(stringResource(R.string.model_server))
                                }
                                if (m.vision) {
                                    if (isNotEmpty()) append(" · ")
                                    append(stringResource(R.string.model_vision))
                                }
                            }
                            subtitle.takeIf { it.isNotBlank() }?.let {
                                Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    },
                    leadingIcon = { RadioButton(selected = selected == m.id, onClick = null, enabled = m.available) },
                    onClick = { open = false; onSelect(m.id) },
                )
            }
            // SPEC §73: cloud models come from the person's own API keys, added on the web
            DropdownMenuItem(
                enabled = false,
                text = {
                    Text(stringResource(R.string.model_byok_hint), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                },
                onClick = {},
            )
        }
    }
}

/** «Alto ▾»: the reasoning level of this chat (SPEC §37.3.1), the server's level names. */
@Composable
private fun ReasoningLevelChip(levels: List<String>, selected: String?, enabled: Boolean, onSelect: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val current = selected?.takeIf { it in levels } ?: levels.firstOrNull()
    val name = current?.let { levelName(it) } ?: ""
    val title = stringResource(R.string.reasoning_level)
    Box {
        ChatChip(
            label = name,
            selected = false,
            onClick = { open = true },
            enabled = enabled,
            height = 34.dp, fontSize = 12.5.sp,
            description = "$title: $name",
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            levels.forEach { level ->
                DropdownMenuItem(
                    text = { Text(levelName(level)) },
                    leadingIcon = { RadioButton(selected = current == level, onClick = null) },
                    onClick = { open = false; onSelect(level) },
                )
            }
        }
    }
}

/** A level's name: the usual three translated, any other the server's own. */
@Composable
private fun levelName(level: String): String = when (level) {
    "low" -> stringResource(R.string.reasoning_level_low)
    "medium" -> stringResource(R.string.reasoning_level_medium)
    "high" -> stringResource(R.string.reasoning_level_high)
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
                Icon(Icons.Rounded.Close, stringResource(R.string.remove_attachment), Modifier.size(14.dp))
            }
        }
    }
}
