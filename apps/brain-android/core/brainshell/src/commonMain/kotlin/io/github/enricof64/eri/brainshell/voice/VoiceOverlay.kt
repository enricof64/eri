// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.voice

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.assist.voice.VoiceChatSession
import io.github.enricof64.eri.shared.assist.voice.VoiceOrbMode
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/** The full-screen voice conversation: the orb at 300 dp (the design's «voice mode»), what ERI hears and says, mute and end. */
@Composable
fun VoiceOverlay(session: VoiceChatSession, onEnd: () -> Unit) {
    val c = BrainTheme.colors
    val st by session.state.collectAsState()
    val mode = when (st.orb) {
        VoiceOrbMode.IDLE -> OrbMode.IDLE; VoiceOrbMode.LISTENING -> OrbMode.LISTENING; VoiceOrbMode.THINKING -> OrbMode.THINKING
        VoiceOrbMode.SPEAKING -> OrbMode.SPEAKING; VoiceOrbMode.ERROR -> OrbMode.ERROR
    }
    val visuals = rememberVoiceVisuals(mode, inputLevel = { st.inputLevel }, outputLevel = session::outputLevel)
    val label = stringResource(
        when {
            st.interrupted -> Res.string.voice_interrupted
            st.muted -> Res.string.voice_muted
            else -> when (st.voice.phase) {
                VoicePhase.CONNECTING -> Res.string.voice_connecting
                VoicePhase.LISTENING -> Res.string.voice_listening
                VoicePhase.HEARING -> Res.string.voice_hearing
                VoicePhase.THINKING, VoicePhase.CONFIRMING -> Res.string.voice_thinking
                VoicePhase.SPEAKING -> Res.string.voice_speaking
                VoicePhase.ERROR -> Res.string.voice_error
                VoicePhase.IDLE -> Res.string.voice_idle
            }
        },
        assistantLabel(),
    )
    Box(Modifier.fillMaxSize().background(c.bg).clickable(enabled = false) {}, contentAlignment = Alignment.Center) {
        Column(Modifier.fillMaxSize().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                RoundButton(Icons.Rounded.Close, stringResource(Res.string.voice_end), onEnd)
            }
            Spacer(Modifier.weight(1f))
            VoiceOrb(visuals, size = 300.dp, style = OrbStyle.VoiceMode)
            Spacer(Modifier.height(28.dp))
            Text(label, style = BrainType.cardTitle, color = c.t1, textAlign = TextAlign.Center)
            val said = st.voice.partialTranscript.ifBlank { st.voice.transcript }
            if (said.isNotBlank()) Text(said, style = BrainType.bodySmall, color = c.t2, textAlign = TextAlign.Center, maxLines = 3, modifier = Modifier.padding(top = 10.dp))
            if (st.voice.answer.isNotBlank()) Text(st.voice.answer, style = BrainType.body, color = c.t1, textAlign = TextAlign.Center, maxLines = 6, modifier = Modifier.padding(top = 10.dp))
            Spacer(Modifier.weight(1f))
            Row(horizontalArrangement = Arrangement.spacedBy(28.dp), verticalAlignment = Alignment.CenterVertically) {
                RoundButton(if (st.muted) Icons.Rounded.MicOff else Icons.Rounded.Mic, stringResource(if (st.muted) Res.string.voice_unmute else Res.string.voice_mute), session::toggleMute)
            }
            Spacer(Modifier.height(24.dp))
        }
    }
}

@Composable
private fun RoundButton(icon: androidx.compose.ui.graphics.vector.ImageVector, description: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(Modifier.size(56.dp).clip(CircleShape).background(c.s2).clickable(onClick = onClick), contentAlignment = Alignment.Center) {
        Icon(icon, description, tint = c.t1, modifier = Modifier.size(26.dp))
    }
}
