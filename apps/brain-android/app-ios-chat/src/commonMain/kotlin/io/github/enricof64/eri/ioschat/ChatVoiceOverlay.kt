// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ioschat

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material.icons.rounded.PhoneInTalk
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.assist.voice.VoiceChatSession
import io.github.enricof64.eri.shared.assist.voice.VoiceOrbMode
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The hands-free voice conversation of ERI Chat on iOS (design `2026-11-16-ios-parity-chat.md` #15): the big orb in its
 * five states, what was heard and what ERI answers, and three buttons (mute, talk / interrupt, end). All the logic is
 * the shared [VoiceChatSession] (the same VAD turn-taking and `/v1/assist/ws` protocol as the Android pill).
 */
@Composable
fun ChatVoiceOverlay(
    session: VoiceChatSession,
    onEnd: () -> Unit,
    modifier: Modifier = Modifier,
    /** The loudspeaker/earpiece choice; null = no button. */
    route: io.github.enricof64.eri.shared.assist.voice.VoiceRouteControl? = null,
) {
    val st by session.state.collectAsState()
    val c = BrainTheme.colors
    val v = st.voice
    val orb = when (st.orb) {
        VoiceOrbMode.IDLE -> OrbMode.IDLE; VoiceOrbMode.LISTENING -> OrbMode.LISTENING; VoiceOrbMode.THINKING -> OrbMode.THINKING
        VoiceOrbMode.SPEAKING -> OrbMode.SPEAKING; VoiceOrbMode.ERROR -> OrbMode.ERROR
    }
    val visuals = rememberVoiceVisuals(orb, { session.inputLevel() }, { session.outputLevel() })
    val label = when {
        st.interrupted -> stringResource(Res.string.chat_voice_interrupted)
        v.error != null || v.phase == VoicePhase.ERROR -> stringResource(Res.string.chat_voice_error)
        else -> when (v.phase) {
            VoicePhase.CONNECTING -> stringResource(Res.string.chat_voice_connecting)
            VoicePhase.LISTENING -> stringResource(Res.string.chat_voice_listening)
            VoicePhase.HEARING -> stringResource(Res.string.chat_voice_hearing)
            VoicePhase.THINKING, VoicePhase.CONFIRMING -> v.status?.takeIf { it.isNotBlank() } ?: stringResource(Res.string.chat_voice_thinking)
            VoicePhase.SPEAKING -> stringResource(Res.string.chat_voice_speaking)
            VoicePhase.IDLE -> stringResource(Res.string.chat_voice_idle)
            else -> stringResource(Res.string.chat_voice_idle)
        }
    }
    val routeState by (route?.state ?: remember { kotlinx.coroutines.flow.MutableStateFlow(io.github.enricof64.eri.shared.assist.voice.VoiceRouteState()) }).collectAsState()
    val heard = v.partialTranscript.ifBlank { v.transcript }
    Surface(modifier.fillMaxSize(), color = c.bg) {
        Column(
            Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(horizontal = Space.gutter, vertical = Space.lg),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                VoiceOrb(visuals, size = 240.dp, style = OrbStyle.Hero)
            }
            Text(label, style = BrainType.cardTitle, color = c.t1, textAlign = TextAlign.Center)
            Spacer(Modifier.height(Space.sm))
            if (heard.isNotBlank()) Text(heard, style = BrainType.body, color = c.t2, textAlign = TextAlign.Center, maxLines = 3)
            if (v.answer.isNotBlank()) {
                Spacer(Modifier.height(Space.xs))
                Text(v.answer, style = BrainType.bodySmall, color = c.t3, textAlign = TextAlign.Center, maxLines = 4)
            }
            Spacer(Modifier.height(Space.xl))
            Row(horizontalArrangement = Arrangement.spacedBy(Space.xl), verticalAlignment = Alignment.CenterVertically) {
                Round(if (st.muted) Icons.Rounded.MicOff else Icons.Rounded.Mic,
                    stringResource(if (st.muted) Res.string.chat_voice_unmute else Res.string.chat_voice_mute), filled = false, onClick = session::toggleMute)
                val speaking = v.phase == VoicePhase.THINKING || v.phase == VoicePhase.SPEAKING
                Round(if (speaking) Icons.Rounded.Stop else Icons.Rounded.Mic,
                    stringResource(if (speaking) Res.string.chat_voice_stop_answer else Res.string.chat_voice_talk), filled = true, size = 72.dp,
                    onClick = if (speaking) session::stopAnswer else session::tapMic)
                if (route != null && routeState.available) Round(
                    if (routeState.earpiece) Icons.Rounded.PhoneInTalk else Icons.AutoMirrored.Rounded.VolumeUp,
                    stringResource(if (routeState.earpiece) Res.string.voice_route_to_speaker else Res.string.voice_route_to_earpiece),
                    filled = routeState.earpiece, onClick = { route.setEarpiece(!routeState.earpiece) },
                )
                Round(Icons.Rounded.Close, stringResource(Res.string.chat_voice_end), filled = false, onClick = onEnd)
            }
        }
    }
}

@Composable
private fun Round(icon: androidx.compose.ui.graphics.vector.ImageVector, description: String, filled: Boolean, size: androidx.compose.ui.unit.Dp = 56.dp, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(size).clip(CircleShape).background(if (filled) c.t1 else c.s2)
            .then(if (filled) Modifier else Modifier.border(BorderStroke(1.dp, c.line), CircleShape))
            .clickable(onClick = onClick).semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (filled) c.bg else c.t2, modifier = Modifier.size(size / 2.4f)) }
}
