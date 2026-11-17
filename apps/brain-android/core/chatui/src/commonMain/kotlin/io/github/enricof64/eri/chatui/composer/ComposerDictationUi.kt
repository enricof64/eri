package io.github.enricof64.eri.chatui.composer

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_dictate
import io.github.enricof64.eri.chatui.resources.chat_dictate_cancel
import io.github.enricof64.eri.chatui.resources.chat_dictate_stop
import io.github.enricof64.eri.chatui.resources.chat_dictation_failed
import io.github.enricof64.eri.chatui.resources.chat_dictation_mic_denied
import io.github.enricof64.eri.chatui.resources.chat_dictation_no_speech
import io.github.enricof64.eri.chatui.resources.chat_dictation_offline
import io.github.enricof64.eri.chatui.resources.chat_dictation_recording
import io.github.enricof64.eri.chatui.resources.chat_dictation_transcribing
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/** The dictation microphone of the composer: idle = outline mic, recording = a filled stop button, transcribing = a spinner. */
@Composable
fun DictationMicButton(d: ComposerDictation, enabled: Boolean = true) {
    val c = BrainTheme.colors
    val st by d.state.collectAsState()
    val recording = st.phase == DictationUi.Phase.RECORDING
    val busy = st.phase == DictationUi.Phase.TRANSCRIBING
    val label = stringResource(if (recording) Res.string.chat_dictate_stop else Res.string.chat_dictate)
    Box(
        Modifier.size(44.dp).clip(CircleShape).background(if (recording) c.rose else c.s2)
            .then(if (recording) Modifier else Modifier.border(BorderStroke(1.dp, c.line), CircleShape))
            .clickable(enabled = enabled && !busy, onClick = d::toggle).semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        when {
            busy -> CircularProgressIndicator(Modifier.size(20.dp), color = c.t2, strokeWidth = 2.dp)
            recording -> Icon(Icons.Rounded.Stop, null, tint = c.bg, modifier = Modifier.size(22.dp))
            else -> Icon(Icons.Rounded.Mic, null, tint = c.t2, modifier = Modifier.size(22.dp))
        }
    }
}

/** The line above the field while dictating («Recording», with an X to throw it away), and the error of the last try. */
@Composable
fun DictationStatus(d: ComposerDictation) {
    val c = BrainTheme.colors
    val st by d.state.collectAsState()
    val error = st.error
    LaunchedEffect(error) { if (error != null) { delay(5000); d.clearError() } }
    when {
        st.phase != DictationUi.Phase.IDLE -> Row(
            Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.xs),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (st.phase == DictationUi.Phase.RECORDING) Box(Modifier.size(8.dp).clip(CircleShape).background(c.rose))
            Text(
                stringResource(if (st.phase == DictationUi.Phase.RECORDING) Res.string.chat_dictation_recording else Res.string.chat_dictation_transcribing),
                style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f),
            )
            val cancel = stringResource(Res.string.chat_dictate_cancel)
            Icon(
                Icons.Rounded.Close, null, tint = c.t3,
                modifier = Modifier.size(28.dp).clip(CircleShape).clickable(onClick = d::cancel).padding(4.dp).semantics { contentDescription = cancel },
            )
        }
        error != null -> Text(
            stringResource(
                when (error) {
                    DictationUi.Error.MIC_DENIED -> Res.string.chat_dictation_mic_denied
                    DictationUi.Error.NO_SPEECH -> Res.string.chat_dictation_no_speech
                    DictationUi.Error.OFFLINE -> Res.string.chat_dictation_offline
                    DictationUi.Error.FAILED -> Res.string.chat_dictation_failed
                },
            ),
            style = BrainType.bodySmall, color = c.rose,
            modifier = Modifier.fillMaxWidth().clickable(onClick = d::clearError).padding(horizontal = Space.md + 4.dp, vertical = Space.xs),
        )
    }
}
