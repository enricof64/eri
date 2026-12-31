// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.assist

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import android.Manifest
import io.github.enricof64.eri.ui.theme.BrainTheme
import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.animateColorAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.Apps
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Done
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.isShiftPressed
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.assist.AttachMenuButton
import io.github.enricof64.eri.assist.AttachmentThumb
import io.github.enricof64.eri.assist.MicRationaleCard
import io.github.enricof64.eri.assist.hasCameraPermission
import io.github.enricof64.eri.assist.vision.PhotoFiles
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import androidx.activity.result.PickVisualMediaRequest
import androidx.compose.foundation.Image
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import android.widget.Toast
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.device.ConfirmBody
import io.github.enricof64.eri.device.PermissionChipFor
import io.github.enricof64.eri.shared.assist.ExecutedAction
import io.github.enricof64.eri.shared.assist.ToolLog
import io.github.enricof64.eri.shared.model.ToolTiming
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.assist.local.Tier
import io.github.enricof64.eri.ui.AssistViewModel
import io.github.enricof64.eri.ui.Author
import io.github.enricof64.eri.ui.ChatMessage
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.assist.orb
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainType
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.heightIn
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.unit.sp
import androidx.compose.ui.unit.em
import androidx.compose.material.icons.rounded.ArrowUpward

private val suggestions = listOf(
    Res.string.assist_sug_agenda,
    Res.string.assist_sug_person,
    Res.string.assist_sug_timer,
    Res.string.assist_sug_remind,
)

/**
 * Chat testuale con ERI sul percorso REST `/v1/assist` (P0).
 * Sotto ogni risposta: i tempi del server e quello visto dal telefono —
 * il progetto chiude le fasi con numeri misurati, e qui si vedono.
 */
@Composable
fun AssistScreen(vm: AssistViewModel, modifier: Modifier = Modifier) {
    val ui by vm.state.collectAsStateWithLifecycle()
    var input by rememberSaveable { mutableStateOf("") }
    val list = rememberLazyListState()
    val ctx = LocalContext.current
    // Conversazione a voce: lo schermo non deve abbassarsi né spegnersi mentre si parla
    // senza toccarlo (telefono di prova, 06/10).
    val view = androidx.compose.ui.platform.LocalView.current
    val voiceOn = ui.voice != null
    // The ERI conversation is on screen: its answers are not notified (push/BrainFocus)
    androidx.compose.runtime.DisposableEffect(Unit) {
        io.github.enricof64.eri.push.BrainFocus.assistScreenShown(true)
        onDispose { io.github.enricof64.eri.push.BrainFocus.assistScreenShown(false) }
    }
    androidx.compose.runtime.DisposableEffect(voiceOn) {
        view.keepScreenOn = voiceOn
        onDispose { view.keepScreenOn = false }
    }
    var askMic by remember { mutableStateOf(false) }
    var micDenied by remember { mutableStateOf(false) }
    val micLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) vm.toggleVoice()
        else {
            // rifiutato e Android non chiederà più: alla prossima, la via delle impostazioni
            micDenied = (ctx as? Activity)?.shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO) == false
            askMic = micDenied
        }
    }

    // Long-press on the nav orb (redesign v1): start listening unless ERI already does.
    val listenReq by vm.listenRequest.collectAsStateWithLifecycle()
    LaunchedEffect(listenReq) {
        if (listenReq == 0L) return@LaunchedEffect
        vm.consumeListen()
        val phase = vm.state.value.voice?.phase
        if (phase != VoicePhase.LISTENING && phase != VoicePhase.HEARING) {
            if (ctx.hasMicPermission()) vm.toggleVoice() else askMic = true
        }
    }

    // P3: immagini — Photo Picker (nessun permesso di archivio) e scatto (CAMERA chiesto al tocco).
    val pickImage = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        uri?.let { vm.attach(it, ImageSource.GALLERY) }
    }
    var photoUri by remember { mutableStateOf<Uri?>(null) }
    val takePicture = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val u = photoUri
        if (ok && u != null) vm.attach(u, ImageSource.CAMERA) else PhotoFiles.clear(ctx)
    }
    val noCameraMsg = stringResource(Res.string.assist_no_camera)
    val cameraPermMsg = stringResource(Res.string.assist_camera_permission)
    fun shoot() {
        val u = PhotoFiles.newUri(ctx).also { photoUri = it }
        runCatching { takePicture.launch(u) }.onFailure {
            Toast.makeText(ctx, noCameraMsg, Toast.LENGTH_SHORT).show()
        }
    }
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) shoot() else Toast.makeText(ctx, cameraPermMsg, Toast.LENGTH_LONG).show()
    }

    LaunchedEffect(ui.messages.size, ui.sending) {
        val count = ui.messages.size + if (ui.sending) 1 else 0
        if (count > 0) list.animateScrollToItem(count - 1)
    }

    // One orb state for the screen: ERI's voice when on, «thinking» while a text turn runs.
    val mode = eriMode(ui.voice?.phase, ui.sending)
    val voiceInput by rememberUpdatedState(ui.voice?.inputLevel ?: 0f)
    val visuals = io.github.enricof64.eri.ui.components.rememberVoiceVisuals(mode, inputLevel = { voiceInput }, outputLevel = vm::voiceOutputLevel, haptics = false)
    val speakingId = if (mode == OrbMode.SPEAKING) ui.messages.lastOrNull { it.author == Author.ERI }?.id else null

    Column(modifier.fillMaxSize().imePadding(), horizontalAlignment = Alignment.CenterHorizontally) {
        EriHeader(mode, onNew = if (ui.messages.isNotEmpty()) vm::newConversation else null, modifier = Modifier.widthIn(max = 760.dp))
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.TopCenter) {
            if (ui.messages.isEmpty() && !ui.sending) {
                EmptyAssist(visuals, mode, onSuggestion = { vm.send(it) })
            } else {
                LazyColumn(
                    state = list,
                    contentPadding = PaddingValues(horizontal = Space.gutter, vertical = Space.lg),
                    verticalArrangement = Arrangement.spacedBy(Space.lg),
                    modifier = Modifier.widthIn(max = 760.dp).fillMaxSize(),
                ) {
                    items(ui.messages, key = { it.id }) { m ->
                        Box(Modifier.animateItem()) { MessageRow(m, live = m.id == speakingId) }
                    }
                    if (ui.sending) item(key = "typing") { Box(Modifier.animateItem()) { Typing(ui.reasoning) } }
                }
            }
        }
        ui.voice?.let { v -> VoiceStrip(v, outputLevel = vm::voiceOutputLevel, onStop = vm::stopVoice) }
        PendingImageRow(
            thumb = ui.pendingThumb, has = ui.pendingImage != null, attaching = ui.attaching, error = ui.attachError,
            voiceOn = ui.voice != null, onRemove = vm::removeAttachment,
            modifier = Modifier.widthIn(max = 760.dp),
        )
        Composer(
            value = input,
            onValueChange = { input = it },
            sending = ui.sending,
            reasoning = ui.reasoning,
            onToggleReasoning = vm::toggleReasoning,
            onSend = { vm.send(input); input = "" },
            voiceOn = ui.voice != null,
            onMic = {
                if (ctx.hasMicPermission()) vm.toggleVoice() else askMic = true
            },
            hasImage = ui.pendingImage != null,
            onGallery = { pickImage.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
            onPhoto = { if (ctx.hasCameraPermission()) shoot() else askCamera.launch(Manifest.permission.CAMERA) },
            modifier = Modifier.widthIn(max = 760.dp),
        )
    }

    if (askMic) {
        AlertDialog(
            onDismissRequest = { askMic = false },
            text = {
                MicRationaleCard(
                    permanentlyDenied = micDenied,
                    onAllow = { askMic = false; micLauncher.launch(Manifest.permission.RECORD_AUDIO) },
                    onOpenSettings = {
                        askMic = false
                        ctx.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", ctx.packageName, null)))
                    },
                    onLater = { askMic = false },
                )
            },
            confirmButton = {},
        )
    }

    ui.voice?.pendingAction?.let { action ->
        AlertDialog(
            onDismissRequest = { vm.resolveVoiceConfirmation(false) },
            icon = { Icon(Icons.Rounded.WarningAmber, null) },
            title = { Text(stringResource(Res.string.assist_confirm)) },
            text = { ConfirmBody(action, onEdit = vm::editVoiceConfirmation) },
            confirmButton = { TextButton(onClick = { vm.resolveVoiceConfirmation(true) }) { Text(stringResource(Res.string.assist_run)) } },
            dismissButton = { TextButton(onClick = { vm.resolveVoiceConfirmation(false) }) { Text(stringResource(Res.string.action_cancel)) } },
        )
    }

    ui.pendingConfirmation?.let { action ->
        AlertDialog(
            onDismissRequest = { vm.resolveConfirmation(false) },
            icon = { Icon(Icons.Rounded.WarningAmber, null) },
            title = { Text(stringResource(Res.string.assist_confirm)) },
            text = { ConfirmBody(action, onEdit = vm::editConfirmation) },
            confirmButton = { TextButton(onClick = { vm.resolveConfirmation(true) }) { Text(stringResource(Res.string.assist_run)) } },
            dismissButton = { TextButton(onClick = { vm.resolveConfirmation(false) }) { Text(stringResource(Res.string.action_cancel)) } },
        )
    }
}

/** The 5 labels of the header, one per orb mode (README «ERI»). */
internal fun eriModeLabel(m: OrbMode): StringResource = when (m) {
    OrbMode.IDLE -> Res.string.assist_mode_idle
    OrbMode.LISTENING -> Res.string.assist_mode_listening
    OrbMode.THINKING -> Res.string.assist_mode_thinking
    OrbMode.SPEAKING -> Res.string.assist_mode_speaking
    OrbMode.ERROR -> Res.string.assist_mode_error
}

/** The empty state's title for each mode. */
internal fun eriTitle(m: OrbMode): StringResource = when (m) {
    OrbMode.IDLE -> Res.string.assist_title_idle
    OrbMode.LISTENING -> Res.string.assist_listening
    OrbMode.THINKING -> Res.string.assist_thinking
    OrbMode.SPEAKING -> Res.string.assist_title_speaking
    OrbMode.ERROR -> Res.string.assist_title_error
}

/** ERI's state: the voice phase when a voice session is open, else «thinking» while a text turn runs. */
internal fun eriMode(phase: VoicePhase?, sending: Boolean): OrbMode = when {
    phase != null -> phase.orb()
    sending -> OrbMode.THINKING
    else -> OrbMode.IDLE
}

/** Header: «ERI» + mode label (Mono 11) + new chat. */
@Composable
private fun EriHeader(mode: OrbMode, onNew: (() -> Unit)?, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().height(56.dp).padding(start = 18.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("ERI", style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s17, letterSpacing = (-0.3).sp), color = c.t1, modifier = Modifier.weight(1f))
        Text(stringResource(eriModeLabel(mode)), style = BrainType.overline.copy(letterSpacing = 0.06.em), color = c.t3)
        IconButton(onClick = { onNew?.invoke() }, enabled = onNew != null) {
            Icon(Icons.Rounded.EditNote, stringResource(Res.string.assist_new_chat), tint = if (onNew != null) c.t1 else c.t3)
        }
    }
}

@Composable
private fun EmptyAssist(visuals: io.github.enricof64.eri.ui.components.VoiceVisuals, mode: OrbMode, onSuggestion: (String) -> Unit) {
    val c = BrainTheme.colors
    val tod = remember { io.github.enricof64.eri.ui.theme.TimeOfDay.now() }
    androidx.compose.foundation.layout.BoxWithConstraints(Modifier.fillMaxSize()) {
    // 250 dp on a phone; smaller when the screen is short (cover screen, keyboard open)
    val orbSize = minOf(250.dp, maxHeight * 0.42f)
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 18.dp).widthIn(max = 560.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        // interactive orb with its rings: follows the finger, swells when pressed
        io.github.enricof64.eri.ui.components.VoiceOrb(
            visuals, size = orbSize,
            style = io.github.enricof64.eri.ui.components.OrbStyle.Hero.copy(bias = tod.bias),
        )
        Text(stringResource(eriTitle(mode), assistantLabel()), style = BrainType.screenTitle.copy(letterSpacing = (-1).sp), color = c.t1, textAlign = TextAlign.Center)
        Text(
            stringResource(Res.string.assist_intro, assistantLabel()),
            style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center,
            modifier = Modifier.widthIn(max = 290.dp),
        )
        Spacer(Modifier.height(12.dp))
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            suggestions.forEach { sg -> val sgText = stringResource(sg); io.github.enricof64.eri.ui.components.BrainButton(stringResource(sg), { onSuggestion(sgText) }, filled = false, height = 38.dp) }
        }
        Spacer(Modifier.height(Space.lg))
    }
}
}

@Composable
private fun MessageRow(m: ChatMessage, live: Boolean = false) {
    val c = BrainTheme.colors
    when (m.author) {
        // user: s2 bubble, radius 20/20/6/20, right-aligned
        Author.USER -> Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            Column(
                Modifier.widthIn(max = 560.dp).padding(start = 48.dp)
                    .clip(RoundedCornerShape(Radii.bubble, Radii.bubble, Radii.bubbleTail, Radii.bubble)).background(c.s2),
            ) {
                // P3: l'immagine mandata con la domanda, in miniatura
                m.image?.let { img ->
                    Image(
                        img.asImageBitmap(), stringResource(Res.string.assist_image_sent),
                        contentScale = ContentScale.Crop,
                        modifier = Modifier.padding(start = 6.dp, end = 6.dp, top = 6.dp).size(width = 180.dp, height = 140.dp)
                            .clip(RoundedCornerShape(16.dp, 16.dp, 6.dp, 6.dp)),
                    )
                }
                Text(m.text, style = BrainType.body, color = c.t1, modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp))
            }
        }
        Author.SYSTEM -> Row(
            Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.field)).background(c.s2).padding(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.WarningAmber, null, tint = c.rose, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(Space.md))
            Text(m.text, style = BrainType.bodySmall, color = c.t1)
        }
        // ERI: 28 dp orb avatar + plain text, no bubble; only the reply being spoken animates
        Author.ERI -> Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(
                size = 28.dp, mode = if (live) OrbMode.SPEAKING else OrbMode.IDLE,
                style = io.github.enricof64.eri.ui.components.OrbStyle.Avatar, animate = live,
            )
            Column(Modifier.weight(1f).padding(top = 2.dp)) {
                if (m.model == "eri-high") Text(stringResource(Res.string.assist_reasoned), style = BrainType.overline, color = c.t3, modifier = Modifier.padding(bottom = 4.dp))
                Text(m.text, style = BrainType.body.copy(fontSize = BrainFontSize.s15_5, lineHeight = 24.sp), color = c.t1)
                if (m.actions.isNotEmpty()) {
                    Spacer(Modifier.height(Space.sm))
                    m.actions.forEach { ActionRow(it) }
                    // P2: strumento senza permesso → chip «Consenti …» (sparisce quando è concesso).
                    m.actions.lastOrNull { !it.ok }?.let { PermissionChipFor(it) }
                }
                Spacer(Modifier.height(Space.sm))
                TimingsRow(m.timings, m.clientMs, m.voiceMs)
                ToolsUsedRow(ToolLog.toolsOf(m.timings))
            }
        }
    }
}

private fun actionIcon(name: String): ImageVector = when (name) {
    "set_timer" -> Icons.Rounded.Timer
    "set_alarm" -> Icons.Rounded.Alarm
    "open_app" -> Icons.Rounded.Apps
    else -> Icons.Rounded.Bolt
}

@Composable
private fun ActionRow(a: ExecutedAction) {
    Row(
        Modifier.padding(vertical = 2.dp).clip(MaterialTheme.shapes.small)
            .background(BrainTheme.colors.s2).padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(actionIcon(a.action.name), null, Modifier.size(16.dp), tint = if (a.ok) BrainTheme.colors.aqua else BrainTheme.colors.rose)
        Spacer(Modifier.width(Space.sm))
        Text(a.action.name, style = MaterialTheme.typography.labelLarge)
        Spacer(Modifier.width(Space.sm))
        Icon(if (a.ok) Icons.Rounded.Done else Icons.Rounded.Close, null, Modifier.size(14.dp), tint = if (a.ok) BrainTheme.colors.aqua else BrainTheme.colors.rose)
        a.detail?.takeIf { !a.ok }?.let {
            Spacer(Modifier.width(Space.sm))
            Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

private fun ms(v: Double?): String? = v?.let { if (it >= 1000) "%.1f s".format(it / 1000) else "${it.toInt()} ms" }

@Composable
private fun TimingsRow(timings: List<Timings>, clientMs: Long?, voiceMs: Long? = null) {
    val t = timings.firstOrNull()
    val serverTotal = timings.mapNotNull { it.total }.takeIf { it.isNotEmpty() }?.sum()
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        clientMs?.let { MetaChip(stringResource(Res.string.assist_t_phone, ms(it.toDouble()).orEmpty())) }
        voiceMs?.let { MetaChip(stringResource(Res.string.assist_t_voice, ms(it.toDouble()).orEmpty())) }
        ms(serverTotal)?.let { MetaChip("server $it") }
        ms(t?.llmFirstToken)?.let { MetaChip(stringResource(Res.string.assist_t_first_token, it)) }
        ms(t?.llmTotal)?.let { MetaChip("LLM $it") }
        timings.flatMap { it.tools }.forEach { tool ->
            MetaChip("${tool.label} ${ms(tool.ms) ?: "—"}", failed = tool.ok == false)
        }
        timings.lastOrNull()?.model?.let { MetaChip(it) }
        // P4: livello del routing (0 regole, 1 modello locale, 2 cloud, 3 ragiona)
        timings.lastOrNull()?.let { Tier.ofServer(it) }?.let { MetaChip("L${it.level} ${it.label}") }
    }
}

/** Diagnostics under a reply: Mono 11, t3, outline `line`; a failed tool gets a rose dot. */
@Composable
private fun MetaChip(text: String, failed: Boolean = false) {
    val c = BrainTheme.colors
    Row(
        Modifier.height(22.dp).clip(CircleShape).border(1.dp, c.line, CircleShape).padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (failed) Box(Modifier.size(5.dp).background(c.rose, CircleShape))
        Text(text, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3, maxLines = 1)
    }
}

/** «Strumenti usati»: tool · fonte · n risultati · ms, chiuso di default. */
@Composable
private fun ToolsUsedRow(tools: List<ToolTiming>) {
    if (tools.isEmpty()) return
    var open by remember { mutableStateOf(false) }
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Column(Modifier.padding(top = Space.xs)) {
        Text(
            (if (open) "▾ " else "▸ ") + stringResource(Res.string.assist_tools_used, tools.size),
            style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = muted,
            modifier = Modifier.clip(MaterialTheme.shapes.small).clickable { open = !open }.padding(vertical = 2.dp),
        )
        if (open) tools.forEach { t ->
            val parts = listOfNotNull(
                t.label,
                t.source,
                t.results?.let { pluralStringResource(Res.plurals.assist_results, it, it) },
                ms(t.ms),
                t.err?.let { stringResource(Res.string.assist_tool_error, ToolLog.shortErr(it)) },
            )
            Text(
                parts.joinToString(" · "),
                style = MaterialTheme.typography.bodySmall,
                color = if (t.ok == false) BrainTheme.colors.rose else muted,
            )
        }
    }
}

/** The thinking row: a thinking orb + what ERI is doing (t3). */
@Composable
private fun Typing(reasoning: Boolean) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        EriOrb(size = 28.dp, mode = OrbMode.THINKING, style = io.github.enricof64.eri.ui.components.OrbStyle.Avatar)
        Text(
            stringResource(if (reasoning) Res.string.assist_typing_reasoning else Res.string.assist_typing_search),
            style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = BrainTheme.colors.t3,
        )
    }
}

/**
 * Composer (redesign v1): a 54 dp pill (s1, `line2` border, soft shadow) with
 * attach, the text, the mic (filled t1 while the voice is on) and send (filled
 * t1). «Ragiona» stays as a chip above it.
 */
@Composable
private fun Composer(
    value: String,
    onValueChange: (String) -> Unit,
    sending: Boolean,
    reasoning: Boolean,
    onToggleReasoning: () -> Unit,
    onSend: () -> Unit,
    voiceOn: Boolean,
    onMic: () -> Unit,
    modifier: Modifier = Modifier,
    hasImage: Boolean = false,
    onGallery: () -> Unit = {},
    onPhoto: () -> Unit = {},
) {
    val c = BrainTheme.colors
    val canSend = (value.isNotBlank() || hasImage) && !sending
    val sendBg by animateColorAsState(if (canSend) c.t1 else c.s2, label = "send")
    val micBg by animateColorAsState(if (voiceOn) c.t1 else Color.Transparent, label = "mic")
    Column(modifier.fillMaxWidth().padding(start = 14.dp, end = 14.dp, top = 4.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        io.github.enricof64.eri.ui.components.BrainChip(stringResource(Res.string.assist_reason), reasoning, onToggleReasoning, icon = Icons.Rounded.Psychology)
        val shape = RoundedCornerShape(27.dp)
        Row(
            Modifier.fillMaxWidth().heightIn(min = 54.dp)
                .shadow(if (c.isDark) 0.dp else 10.dp, shape, ambientColor = Color.Black.copy(alpha = 0.35f), spotColor = Color.Black.copy(alpha = 0.35f))
                .clip(shape).background(c.s1).border(1.dp, c.line2, shape)
                .padding(start = 4.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            // P3: galleria o foto
            AttachMenuButton(onGallery = onGallery, onPhoto = onPhoto)
            TextField(
                value = value, onValueChange = onValueChange,
                placeholder = { Text(stringResource(Res.string.assist_write, assistantLabel()), style = BrainType.body, color = c.t3) },
                textStyle = BrainType.body.copy(color = c.t1),
                maxLines = 5,
                colors = TextFieldDefaults.colors(
                    focusedContainerColor = Color.Transparent, unfocusedContainerColor = Color.Transparent,
                    focusedIndicatorColor = Color.Transparent, unfocusedIndicatorColor = Color.Transparent,
                    cursorColor = c.t1,
                ),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(onSend = { if (canSend) onSend() }),
                // Invio da tastiera fisica (o adb) = invia; Shift+Invio = a capo.
                // Senza, il campo multilinea inseriva un a capo e non partiva nulla
                // (visto sull'emulatore il 2026-10-06).
                modifier = Modifier.weight(1f).onPreviewKeyEvent { e ->
                    if (e.key == Key.Enter && !e.isShiftPressed) {
                        if (e.type == KeyEventType.KeyUp && canSend) onSend()
                        true
                    } else false
                },
            )
            // Voce (P1): la stessa sessione WebSocket dell'Assist.
            Box(
                Modifier.size(42.dp).clip(CircleShape).background(micBg).clickable(onClick = onMic),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Mic, stringResource(Res.string.nav_talk_eri, assistantLabel()), tint = if (voiceOn) c.bg else c.t1, modifier = Modifier.size(21.dp)) }
            Box(
                Modifier.size(42.dp).clip(CircleShape).background(sendBg).clickable(enabled = canSend, onClick = onSend),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.ArrowUpward, stringResource(Res.string.assist_send), tint = if (canSend) c.bg else c.t3, modifier = Modifier.size(21.dp)) }
        }
    }
}

/** Striscia della conversazione a voce sopra il campo di testo: fase, ciò che si sente, stop. */
@Composable
private fun VoiceStrip(v: VoiceState, outputLevel: () -> Float, onStop: () -> Unit) {
    val line = when (v.phase) {
        VoicePhase.CONNECTING -> stringResource(Res.string.assist_connecting)
        VoicePhase.LISTENING -> if (v.followup) stringResource(Res.string.assist_listening_again) else stringResource(Res.string.assist_listening)
        VoicePhase.HEARING -> stringResource(Res.string.assist_listening)
        VoicePhase.THINKING -> v.status ?: v.transcript.takeIf { it.isNotBlank() }?.let { "«$it»" } ?: stringResource(Res.string.assist_thinking)
        VoicePhase.SPEAKING -> v.answer.ifBlank { "…" }
        VoicePhase.CONFIRMING -> stringResource(Res.string.assist_needs_confirm)
        VoicePhase.ERROR -> v.error ?: androidx.compose.ui.res.stringResource(io.github.enricof64.eri.R.string.error_generic)
        VoicePhase.IDLE -> v.error ?: if (!v.micAvailable) stringResource(Res.string.assist_mic_unavailable) else stringResource(Res.string.assist_tap_mic)
    }
    val input by rememberUpdatedState(v.inputLevel)
    val visuals = io.github.enricof64.eri.ui.components.rememberVoiceVisuals(
        mode = v.phase.orb(), inputLevel = { input }, outputLevel = outputLevel,
    )
    Surface(
        color = BrainTheme.colors.s1,
        shape = CircleShape,
        border = androidx.compose.foundation.BorderStroke(1.dp, BrainTheme.colors.line2),
        modifier = Modifier.widthIn(max = 760.dp).fillMaxWidth().padding(horizontal = 14.dp),
    ) {
        Row(Modifier.padding(start = Space.md, end = Space.xs), verticalAlignment = Alignment.CenterVertically) {
            // same living orb as the assistant pill and ERI Chat's voice mode
            io.github.enricof64.eri.ui.components.VoiceOrb(visuals, size = 40.dp)
            Spacer(Modifier.width(Space.sm))
            Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                io.github.enricof64.eri.ui.components.VoiceWaveform(visuals, Modifier.matchParentSize().alpha(0.3f))
                Text(line, style = BrainType.bodySmall, color = BrainTheme.colors.t1, maxLines = 2)
            }
            IconButton(onClick = onStop) { Icon(Icons.Rounded.Close, stringResource(Res.string.assist_close_voice)) }
        }
    }
}

/** P3: l'immagine scelta che parte col prossimo turno, con la X per toglierla. */
@Composable
private fun PendingImageRow(
    thumb: android.graphics.Bitmap?,
    has: Boolean,
    attaching: Boolean,
    error: String?,
    voiceOn: Boolean,
    onRemove: () -> Unit,
    modifier: Modifier = Modifier,
) {
    if (!has && !attaching && error == null) return
    Row(
        modifier.fillMaxWidth().padding(horizontal = Space.lg, vertical = Space.xs),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (has) {
            AttachmentThumb(thumb, onRemove = onRemove, size = 64)
            Spacer(Modifier.width(Space.md))
        }
        Text(
            when {
                error != null -> error
                attaching -> stringResource(Res.string.assist_preparing_image)
                voiceOn -> stringResource(Res.string.assist_goes_with_next_voice)
                else -> stringResource(Res.string.assist_goes_with_next)
            },
            style = MaterialTheme.typography.bodySmall,
            color = if (error != null) BrainTheme.colors.rose else MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}
