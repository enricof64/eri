// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.voice

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Chat
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material.icons.rounded.PhoneInTalk
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** What the voice mode says under the orb, by phase (pure: the state label and which caption to show). */
enum class VoiceModeLabel { CONNECTING, READY, LISTENING, HEARING, THINKING, SPEAKING, MUTED, ERROR }

object VoiceModeText {
    fun label(phase: VoicePhase, muted: Boolean, starting: Boolean): VoiceModeLabel = when {
        starting -> VoiceModeLabel.CONNECTING
        muted && phase != VoicePhase.SPEAKING && phase != VoicePhase.THINKING -> VoiceModeLabel.MUTED
        else -> when (phase) {
            VoicePhase.CONNECTING -> VoiceModeLabel.CONNECTING
            VoicePhase.LISTENING -> VoiceModeLabel.LISTENING
            VoicePhase.HEARING -> VoiceModeLabel.HEARING
            VoicePhase.THINKING, VoicePhase.CONFIRMING -> VoiceModeLabel.THINKING
            VoicePhase.SPEAKING -> VoiceModeLabel.SPEAKING
            VoicePhase.ERROR -> VoiceModeLabel.ERROR
            VoicePhase.IDLE -> VoiceModeLabel.READY
        }
    }

    /** «1:07»: the call's length. */
    fun clock(ms: Long): String {
        val s = (ms / 1000).coerceAtLeast(0)
        return "${s / 60}:${(s % 60).toString().padStart(2, '0')}"
    }

    /** The live caption: what the user says while listening, ERI's words while speaking (the tail, it grows). */
    fun caption(label: VoiceModeLabel, transcript: String, answer: String, status: String?, error: String?): String? = when (label) {
        VoiceModeLabel.LISTENING, VoiceModeLabel.HEARING -> transcript.trim().ifEmpty { null }?.let { "“$it”" }
        VoiceModeLabel.THINKING -> status?.trim()?.ifEmpty { null } ?: transcript.trim().ifEmpty { null }?.let { "“$it”" }
        VoiceModeLabel.SPEAKING -> answer.trim().ifEmpty { null }?.let { tail(it) }
        VoiceModeLabel.ERROR -> error
        else -> null
    }

    private fun tail(s: String, max: Int = 180): String =
        if (s.length <= max) s else "…" + s.takeLast(max).substringAfter(' ', s.takeLast(max))
}

/**
 * The full-screen voice mode of ERI Chat (redesign v1), on the existing
 * in-chat voice pipeline ([ChatVoiceChat]: VAD turn-taking, STT → ERI → TTS,
 * barge-in). Header: ▾ back to the chat (the call goes on, the compact bar
 * shows it), agent, timer with a rose dot. The 300 dp interactive orb follows
 * the microphone or ERI's voice (`VoiceOrbState`); a tap on it talks / closes
 * the sentence / interrupts ERI. Under it the state (Mono) and the live caption.
 * Buttons: mute (filled when muted), chat (back to the chat), end (72 dp, rose).
 */
@Composable
fun VoiceModeScreen(
    ui: VoiceChatUiState,
    agentName: String,
    outputLevel: () -> Float,
    onMinimize: () -> Unit,
    onMic: () -> Unit,
    onMute: () -> Unit,
    onEnd: () -> Unit,
    modifier: Modifier = Modifier,
    onSpeaker: () -> Unit = {},
) {
    val c = BrainTheme.colors
    io.github.enricof64.eri.chat.ui.KeepScreenOn()
    io.github.enricof64.eri.chat.ui.PlatformBackHandler(onBack = onMinimize)
    val v = ui.voice
    val phase = if (ui.starting) VoicePhase.CONNECTING else v.phase
    val label = VoiceModeText.label(v.phase, ui.muted, ui.starting)
    val input by rememberUpdatedState(v.inputLevel)
    val visuals = rememberVoiceVisuals(voiceOrbMode(phase, ui.muted), inputLevel = { input }, outputLevel = outputLevel)
    var now by remember { mutableLongStateOf(kotlin.time.Clock.System.now().toEpochMilliseconds()) }
    LaunchedEffect(ui.startedAt) {
        while (true) {
            now = kotlin.time.Clock.System.now().toEpochMilliseconds()
            delay(1000)
        }
    }
    val stateText = when (label) {
        VoiceModeLabel.CONNECTING -> stringResource(Res.string.voice_chat_connecting)
        VoiceModeLabel.READY -> stringResource(Res.string.voice_mode_ready)
        VoiceModeLabel.LISTENING -> stringResource(Res.string.voice_chat_listening)
        VoiceModeLabel.HEARING -> stringResource(Res.string.voice_chat_hearing)
        VoiceModeLabel.THINKING -> stringResource(Res.string.voice_chat_thinking)
        VoiceModeLabel.SPEAKING -> stringResource(Res.string.voice_chat_speaking, agentName)
        VoiceModeLabel.MUTED -> stringResource(Res.string.voice_chat_muted)
        VoiceModeLabel.ERROR -> stringResource(Res.string.voice_mode_error)
    }.trimEnd('…', '.').uppercase()
    val caption = VoiceModeText.caption(label, v.transcript, v.answer, v.status, v.error)
        ?: when (label) {
            VoiceModeLabel.THINKING -> "…"
            VoiceModeLabel.CONNECTING -> ""
            else -> stringResource(Res.string.voice_mode_idle_caption)
        }
    val talk = stringResource(Res.string.voice_chat_talk)
    Column(modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()) {
        Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            RoundButton(Icons.Rounded.KeyboardArrowDown, stringResource(Res.string.voice_mode_minimize), onMinimize, size = 44.dp, iconSize = 23.dp,
                outline = false)
            Text(agentName, style = BrainType.cardTitle.copy(fontSize = 16.sp), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f))
            Row(
                Modifier.padding(end = 10.dp).height(28.dp).clip(CircleShape).background(c.s2).padding(horizontal = 10.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Box(Modifier.size(6.dp).clip(CircleShape).background(c.rose))
                Text(VoiceModeText.clock(now - ui.startedAt), style = BrainType.mono.copy(fontSize = 11.sp), color = c.t2)
            }
        }
        Column(
            Modifier.weight(1f).fillMaxWidth().padding(horizontal = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(18.dp, Alignment.CenterVertically),
        ) {
            val canTalk = !ui.starting && v.phase != VoicePhase.CONFIRMING
            Box(
                Modifier.size(300.dp).clickable(
                    enabled = canTalk, role = Role.Button, onClickLabel = talk,
                    interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onMic,
                ).semantics { contentDescription = talk },
                contentAlignment = Alignment.Center,
            ) { VoiceOrb(visuals, size = 300.dp, style = OrbStyle.VoiceMode) }
            Text(stateText, style = BrainType.overline.copy(letterSpacing = 0.1.em), color = c.t3)
            Text(
                caption,
                style = BrainType.body.copy(fontSize = 21.sp, lineHeight = 29.4.sp, fontWeight = FontWeight.Medium, letterSpacing = (-0.3).sp),
                color = when (label) {
                    VoiceModeLabel.LISTENING, VoiceModeLabel.HEARING -> c.t2
                    VoiceModeLabel.ERROR -> c.rose
                    else -> c.t1
                },
                textAlign = TextAlign.Center, maxLines = 5, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.widthIn(max = 560.dp).heightIn(min = 60.dp).semantics { liveRegion = LiveRegionMode.Polite },
            )
        }
        Row(Modifier.fillMaxWidth().padding(top = 10.dp, bottom = 36.dp), horizontalArrangement = Arrangement.spacedBy(22.dp, Alignment.CenterHorizontally),
            verticalAlignment = Alignment.CenterVertically) {
            RoundButton(
                if (ui.muted) Icons.Rounded.MicOff else Icons.Rounded.Mic,
                stringResource(if (ui.muted) Res.string.voice_chat_unmute else Res.string.voice_chat_mute),
                onMute, filled = ui.muted, enabled = !ui.starting,
            )
            if (ui.routeToggle) RoundButton(
                if (ui.earpiece) Icons.Rounded.PhoneInTalk else Icons.AutoMirrored.Rounded.VolumeUp,
                stringResource(if (ui.earpiece) Res.string.voice_route_to_speaker else Res.string.voice_route_to_earpiece),
                onSpeaker, filled = ui.earpiece, enabled = !ui.starting,
            )
            RoundButton(Icons.AutoMirrored.Rounded.Chat, stringResource(Res.string.voice_mode_minimize), onMinimize)
            val end = stringResource(Res.string.voice_chat_end)
            Box(
                Modifier.size(72.dp).clip(CircleShape).background(c.rose).clickable(role = Role.Button, onClick = onEnd)
                    .semantics { contentDescription = end },
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.CallEnd, null, tint = Color(0xFF1A0A08), modifier = Modifier.size(30.dp)) }
        }
    }
}

@Composable
private fun RoundButton(
    icon: ImageVector,
    description: String,
    onClick: () -> Unit,
    size: Dp = 58.dp,
    iconSize: Dp = 24.dp,
    filled: Boolean = false,
    outline: Boolean = true,
    enabled: Boolean = true,
) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(size).clip(CircleShape).background(if (filled) c.t1 else Color.Transparent)
            .then(if (outline) Modifier.border(1.dp, c.line2, CircleShape) else Modifier)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (filled) c.bg else c.t1, modifier = Modifier.size(iconSize)) }
}
