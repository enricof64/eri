// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.voice

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material.icons.rounded.OpenInFull
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.ui.KeepScreenOn
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.VoiceWaveform
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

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
    KeepScreenOn()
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
            VoicePhase.SPEAKING -> stringResource(Res.string.voice_chat_speaking, io.github.enricof64.eri.shared.model.AssistantNames.isolate(assistantName))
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
            Modifier.weight(1f).heightIn(min = 44.dp).clip(RoundedCornerShape(Radii.row))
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
            stringResource(if (ui.muted) Res.string.voice_chat_unmute else Res.string.voice_chat_mute), onMute, enabled = !ui.starting)
        BarButton(Icons.Rounded.Stop, stringResource(Res.string.voice_chat_stop), onStop,
            enabled = phase == VoicePhase.THINKING || phase == VoicePhase.SPEAKING)
        val end = stringResource(Res.string.voice_chat_end)
        // 48 dp hit box around the 40 dp circle; the icon takes the screen colour (>= 4.5:1 on rose in both themes)
        Box(
            Modifier.padding(start = 2.dp).size(48.dp).clip(CircleShape)
                .clickable(role = Role.Button, onClick = onEnd).semantics { contentDescription = end },
            contentAlignment = Alignment.Center,
        ) {
            Box(Modifier.size(40.dp).clip(CircleShape).background(c.rose), contentAlignment = Alignment.Center) {
                Icon(Icons.Rounded.CallEnd, null, Modifier.size(20.dp), tint = c.bg)
            }
        }
    }
}

@Composable
private fun BarButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: () -> Unit,
                      enabled: Boolean = true, iconSize: androidx.compose.ui.unit.Dp = 21.dp) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(48.dp).clip(CircleShape).clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, Modifier.size(iconSize), tint = if (enabled) c.t1 else c.t3) }
}
