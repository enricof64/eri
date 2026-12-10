// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.voice

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationState
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import org.jetbrains.compose.resources.stringResource

/**
 * SPEC §91: the dictation's TENTATIVE text drawn after what is in the field,
 * muted and italic. The field's value never changes (cursor, selection and
 * undo stay the user's); the final text is inserted where the partial was
 * drawn, at the cursor ([DictationInsertion]), so nothing moves when it lands.
 */
class TentativeSuffix(private val partial: String, private val style: SpanStyle, private val at: Int = Int.MAX_VALUE) : VisualTransformation {
    override fun filter(text: AnnotatedString): TransformedText {
        if (partial.isBlank()) return TransformedText(text, OffsetMapping.Identity)
        val p = at.coerceIn(0, text.length)
        val tail = DictationInsertion.tentative(text.text, p, partial)
        val n = tail.length
        return TransformedText(
            buildAnnotatedString { append(text.subSequence(0, p)); withStyle(style) { append(tail) }; append(text.subSequence(p, text.length)) },
            object : OffsetMapping {
                // the cursor stays before the tentative words
                override fun originalToTransformed(offset: Int) = if (offset <= p) offset else offset + n
                override fun transformedToOriginal(offset: Int) = if (offset <= p) offset else if (offset < p + n) p else offset - n
            },
        )
    }

    override fun equals(other: Any?) = other is TentativeSuffix && other.partial == partial && other.style == style && other.at == at
    override fun hashCode() = (partial.hashCode() * 31 + style.hashCode()) * 31 + at
}

/** Debug gallery only: a dictation state shown by the composers instead of their real one (screenshots). */
val LocalDictationPreview = androidx.compose.runtime.staticCompositionLocalOf<DictationState?> { null }

/** The field's [VisualTransformation] for this dictation state (none without a partial). */
@Composable
fun tentativeDictation(state: DictationState, at: Int = Int.MAX_VALUE): VisualTransformation {
    val color = BrainTheme.colors.t3
    val partial = if (state.phase == DictationPhase.IDLE) "" else state.partial
    return remember(partial, color, at) {
        if (partial.isBlank()) VisualTransformation.None else TentativeSuffix(partial, SpanStyle(color = color, fontStyle = FontStyle.Italic), at)
    }
}

/** The text of a dictation error, said once (toast) by the composer. */
@Composable
fun dictationErrorText(e: DictationError): String = stringResource(
    when (e) {
        DictationError.NO_SPEECH -> Res.string.dictation_no_speech
        DictationError.MIC -> Res.string.mic_unavailable
        DictationError.OFFLINE -> Res.string.dictation_offline
        DictationError.FAILED -> Res.string.dictation_failed
    },
)

/** Shows a dictation error once through [onNotice], then clears it with [onClear]. */
@Composable
fun DictationErrors(onClear: () -> Unit, state: DictationState, onNotice: (String) -> Unit) {
    val e = state.error ?: return
    val text = dictationErrorText(e)
    LaunchedEffect(e, state) {
        onNotice(text)
        onClear()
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

