package io.github.enricof64.eri.chat.voice

import android.Manifest
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationState
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.OrbStyle
import androidx.compose.foundation.border
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.rounded.OpenInFull
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.heightIn
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.semantics.Role
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.VoiceWaveform
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * SPEC §91: the dictation's TENTATIVE text drawn after what is in the field,
 * muted and italic. The field's value never changes (cursor, selection and
 * undo stay the user's); the final text is inserted where the partial was
 * drawn ([DictationSession.insert]), so nothing moves when it lands.
 */
class TentativeSuffix(private val partial: String, private val style: SpanStyle) : VisualTransformation {
    override fun filter(text: AnnotatedString): TransformedText {
        if (partial.isBlank()) return TransformedText(text, OffsetMapping.Identity)
        val tail = DictationSession.insert(text.text, partial).removePrefix(text.text)
        val n = text.length
        return TransformedText(
            buildAnnotatedString { append(text); withStyle(style) { append(tail) } },
            object : OffsetMapping {
                override fun originalToTransformed(offset: Int) = offset
                override fun transformedToOriginal(offset: Int) = minOf(offset, n)
            },
        )
    }

    override fun equals(other: Any?) = other is TentativeSuffix && other.partial == partial && other.style == style
    override fun hashCode() = partial.hashCode() * 31 + style.hashCode()
}

/** Debug gallery only: a dictation state shown by the composers instead of their real one (screenshots). */
val LocalDictationPreview = androidx.compose.runtime.staticCompositionLocalOf<DictationState?> { null }

/** The field's [VisualTransformation] for this dictation state (none without a partial). */
@Composable
fun tentativeDictation(state: DictationState): VisualTransformation {
    val color = BrainTheme.colors.t3
    val partial = if (state.phase == DictationPhase.IDLE) "" else state.partial
    return remember(partial, color) {
        if (partial.isBlank()) VisualTransformation.None else TentativeSuffix(partial, SpanStyle(color = color, fontStyle = FontStyle.Italic))
    }
}

/** Dictation for one composer: lives as long as it, ends when it leaves the screen. */
@Composable
fun rememberChatDictation(onText: (String) -> Unit): ChatDictation {
    val context = LocalContext.current
    val latest by rememberUpdatedState(onText)
    val d = remember { ChatDictation(context, context.chatContainer) { t -> latest(t) } }
    DisposableEffect(d) { onDispose { d.close() } }
    return d
}

/** Asks for the microphone if needed, then runs [action]; [onDenied] if refused. */
@Composable
fun rememberWithMic(onDenied: () -> Unit): (() -> Unit) -> Unit {
    val context = LocalContext.current
    var pending by remember { mutableStateOf<(() -> Unit)?>(null) }
    val denied by rememberUpdatedState(onDenied)
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        val p = pending
        pending = null
        if (granted && p != null) p() else denied()
    }
    return { action ->
        if (context.canRecord()) action() else {
            pending = action
            ask.launch(Manifest.permission.RECORD_AUDIO)
        }
    }
}

/** The text of a dictation error, said once (toast) by the composer. */
@Composable
fun dictationErrorText(e: DictationError): String = stringResource(
    when (e) {
        DictationError.NO_SPEECH -> R.string.dictation_no_speech
        DictationError.MIC -> R.string.mic_unavailable
        DictationError.OFFLINE -> R.string.dictation_offline
        DictationError.FAILED -> R.string.dictation_failed
    },
)

/** Shows a dictation error once through [onNotice], then clears it. */
@Composable
fun DictationErrors(d: ChatDictation, state: DictationState, onNotice: (String) -> Unit) {
    val e = state.error ?: return
    val text = dictationErrorText(e)
    LaunchedEffect(e, state) {
        onNotice(text)
        d.clearError()
    }
}

/**
 * The composer's mic (redesign v1: 36 dp, transparent, t1): tap to dictate; a
 * filled t1 stop with a ring that breathes with the voice while recording
 * (tap = stop), a spinner while our STT transcribes.
 */
@Composable
fun DictationButton(state: DictationState, enabled: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    when (state.phase) {
        DictationPhase.IDLE -> {
            val label = stringResource(Res.string.voice_input)
            Box(
                modifier.size(36.dp).clip(CircleShape).clickable(enabled = enabled, role = Role.Button, onClick = onClick)
                    .semantics { contentDescription = label },
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Mic, null, Modifier.size(21.dp), tint = if (enabled) c.t1 else c.t3) }
        }
        DictationPhase.RECORDING -> {
            val level by animateFloatAsState(state.level, label = "dictation-level")
            val label = stringResource(Res.string.dictation_stop)
            Box(modifier.size(40.dp).semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
                Box(Modifier.size(40.dp).scale(0.75f + 0.45f * level).clip(CircleShape).background(c.s3))
                Box(
                    Modifier.size(32.dp).clip(CircleShape).background(c.t1).clickable(role = Role.Button, onClick = onClick),
                    contentAlignment = Alignment.Center,
                ) { Icon(Icons.Rounded.Stop, null, Modifier.size(17.dp), tint = c.bg) }
            }
        }
        DictationPhase.TRANSCRIBING -> {
            val label = stringResource(Res.string.dictation_transcribing)
            Box(modifier.size(36.dp).semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
                CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = c.t2)
            }
        }
    }
}

/**
 * The orb's mode for a voice-chat phase: connecting/confirming look like
 * thinking, a muted mic outside ERI's turn is idle.
 */
fun voiceOrbMode(phase: VoicePhase, muted: Boolean = false): OrbMode = when (phase) {
    VoicePhase.LISTENING, VoicePhase.HEARING -> if (muted) OrbMode.IDLE else OrbMode.LISTENING
    VoicePhase.THINKING, VoicePhase.CONFIRMING, VoicePhase.CONNECTING -> OrbMode.THINKING
    VoicePhase.SPEAKING -> OrbMode.SPEAKING
    VoicePhase.ERROR -> OrbMode.ERROR
    VoicePhase.IDLE -> OrbMode.IDLE
}

/**
 * The compact bar of a voice chat while the full-screen voice mode is closed
 * (it replaces the composer): the orb (tap = talk), what is happening (tap =
 * back to the voice mode), mute, stop the answer, end. Keeps the screen on.
 */
@Composable
fun VoiceChatBar(
    ui: VoiceChatUiState,
    assistantName: String,
    outputLevel: () -> Float,
    onMic: () -> Unit,
    onMute: () -> Unit,
    onStop: () -> Unit,
    onEnd: () -> Unit,
    modifier: Modifier = Modifier,
    onExpand: (() -> Unit)? = null,
) {
    val view = LocalView.current
    DisposableEffect(view) {
        view.keepScreenOn = true
        onDispose { view.keepScreenOn = false }
    }
    val c = BrainTheme.colors
    val v = ui.voice
    val phase = if (ui.starting) VoicePhase.CONNECTING else v.phase
    val status = when {
        ui.muted && phase != VoicePhase.SPEAKING && phase != VoicePhase.THINKING -> stringResource(Res.string.voice_chat_muted)
        else -> when (phase) {
            VoicePhase.CONNECTING -> stringResource(Res.string.voice_chat_connecting)
            VoicePhase.LISTENING -> stringResource(Res.string.voice_chat_listening)
            VoicePhase.HEARING -> stringResource(Res.string.voice_chat_hearing)
            VoicePhase.THINKING -> v.status ?: stringResource(Res.string.voice_chat_thinking)
            VoicePhase.SPEAKING -> stringResource(Res.string.voice_chat_speaking, assistantName)
            VoicePhase.CONFIRMING -> stringResource(Res.string.voice_chat_thinking)
            VoicePhase.IDLE -> stringResource(Res.string.voice_chat_idle)
            VoicePhase.ERROR -> v.error ?: stringResource(Res.string.voice_chat_idle)
        }
    }
    // One frame loop drives orb and waveform from the mic (listening) or ERI's voice (speaking):
    // no recomposition per level change, paused when the screen is not visible.
    val input by rememberUpdatedState(v.inputLevel)
    val visuals = rememberVoiceVisuals(voiceOrbMode(phase, ui.muted), inputLevel = { input }, outputLevel = outputLevel)
    val shape = RoundedCornerShape(26.dp)
    Row(
        modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 6.dp, bottom = 14.dp)
            .clip(shape).background(c.s1).border(1.dp, c.line2, shape).padding(horizontal = 8.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val micLabel = stringResource(Res.string.voice_chat_talk)
        val canTalk = !ui.starting && phase != VoicePhase.CONFIRMING
        // The orb IS the talk button: tap = listen again / close the sentence / interrupt.
        Box(
            Modifier.size(48.dp).clip(CircleShape)
                .clickable(enabled = canTalk, role = Role.Button, onClickLabel = micLabel, onClick = onMic)
                .semantics { contentDescription = micLabel },
            contentAlignment = Alignment.Center,
        ) {
            VoiceOrb(visuals, size = 48.dp, style = OrbStyle.ComposerButton)
            if (ui.muted) Icon(Icons.Rounded.MicOff, null, Modifier.size(18.dp), tint = c.t1)
        }
        Spacer(Modifier.width(Space.sm))
        val expandLabel = stringResource(Res.string.voice_mode_expand)
        Box(
            Modifier.weight(1f).heightIn(min = 44.dp).clip(RoundedCornerShape(14.dp))
                .then(if (onExpand != null) Modifier.clickable(role = Role.Button, onClickLabel = expandLabel, onClick = onExpand) else Modifier),
            contentAlignment = Alignment.CenterStart,
        ) {
            VoiceWaveform(visuals, Modifier.matchParentSize().alpha(0.3f))
            Text(status, style = BrainType.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis,
                color = if (phase == VoicePhase.ERROR) c.rose else c.t1,
                modifier = Modifier.padding(horizontal = Space.xs))
        }
        if (onExpand != null) BarButton(Icons.Rounded.OpenInFull, expandLabel, onExpand, iconSize = 18.dp)
        BarButton(if (ui.muted) Icons.Rounded.Mic else Icons.Rounded.MicOff,
            stringResource(if (ui.muted) R.string.voice_chat_unmute else R.string.voice_chat_mute), onMute, enabled = !ui.starting)
        BarButton(Icons.Rounded.Stop, stringResource(Res.string.voice_chat_stop), onStop,
            enabled = phase == VoicePhase.THINKING || phase == VoicePhase.SPEAKING)
        val end = stringResource(Res.string.voice_chat_end)
        Box(
            Modifier.padding(start = 2.dp).size(40.dp).clip(CircleShape).background(c.rose)
                .clickable(role = Role.Button, onClick = onEnd).semantics { contentDescription = end },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Rounded.CallEnd, null, Modifier.size(20.dp), tint = androidx.compose.ui.graphics.Color(0xFF1A0A08)) }
    }
}

@Composable
private fun BarButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: () -> Unit,
                      enabled: Boolean = true, iconSize: androidx.compose.ui.unit.Dp = 21.dp) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(38.dp).clip(CircleShape).clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, Modifier.size(iconSize), tint = if (enabled) c.t1 else c.t3) }
}
