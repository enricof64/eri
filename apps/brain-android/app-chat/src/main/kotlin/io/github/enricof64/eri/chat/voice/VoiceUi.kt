// SPDX-License-Identifier: AGPL-3.0-only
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

/** Shows a dictation error once through [onNotice], then clears it. */
@Composable
fun DictationErrors(d: ChatDictation, state: DictationState, onNotice: (String) -> Unit) =
    DictationErrors(onClear = { d.clearError() }, state = state, onNotice = onNotice)
