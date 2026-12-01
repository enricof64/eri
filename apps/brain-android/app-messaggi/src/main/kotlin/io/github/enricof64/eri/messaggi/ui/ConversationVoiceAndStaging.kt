// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.data.WaveformExtractor
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import java.io.File
import kotlin.math.sqrt
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Bug fix (FIX 5, real-device report: "when I take a picture... it sends immediately...
 * instead it should go back to the message"): the WhatsApp-style "staged, awaiting caption + explicit
 * send" row for a just-picked/just-captured [StagedAttachment], shown right above the composer —
 * see [ConversationViewModel.stagedAttachment]'s own doc. Deliberately a simple icon+label chip,
 * not a real decoded thumbnail: this is a bug-fix round, not a redesign, and the behavioural fix
 * (stage, don't auto-send) does not need one to be correct — a future stage can add a real
 * preview image on top of this same staging mechanism. */
@Composable
internal fun StagedAttachmentPreview(staged: StagedAttachment, onRemove: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Row(
        modifier.fillMaxWidth().clip(shape).background(c.s2)
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            Modifier.size(36.dp).clip(RoundedCornerShape(10.dp)).background(c.s1),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                if (staged.isVideo) Icons.Rounded.Videocam else Icons.Rounded.PhotoLibrary,
                contentDescription = null, tint = c.t2, modifier = Modifier.size(18.dp),
            )
        }
        Text(
            stringResource(if (staged.isVideo) Res.string.staged_video_ready else Res.string.staged_photo_ready),
            style = BrainType.bodySmall, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f),
        )
        IconButton(onClick = onRemove, modifier = Modifier.size(32.dp)) {
            Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.cancel), tint = c.t3)
        }
    }
}

/** Synthetic [AudioPlaybackController] event id for a staged, not-yet-sent voice note (feature
 * request, Part B) — the file has no real `event_id` yet (the message does not exist on the wire
 * until Send is tapped), but [AudioPlaybackController.toggle]/[stopIfPlaying] need SOME stable
 * key to track "is THIS the thing currently playing" against. Never collides with a real one:
 * Matrix event ids always start with `$`. */
internal const val STAGED_VOICE_NOTE_EVENT_ID = "staged-voice-note"

/** Raw `MediaRecorder.getMaxAmplitude()` output (0..32767 for 16-bit audio) to a `0f..1f` visual
 * scale for [RecordingIndicatorContent]'s pulsing dot (feature request, Part A point 2) — a pure
 * function so it is unit-testable without a real recorder (see [VoiceRecorder.currentAmplitude]'s
 * own doc on why that one itself is not, in this module with no Robolectric/mockk). `sqrt`, same
 * compression [bucketize] in `WaveformExtractor.kt` already uses for the received-voice-note
 * waveform (loudness reads as roughly logarithmic, and a plain linear scale makes normal speech
 * barely move the dot) — a small floor keeps the dot from ever visually "turning off" while still
 * recording, same `0.05f`-style convention [bucketize] documents for its own bars. */
internal fun normalizedAmplitude(raw: Int): Float =
    sqrt((raw.coerceAtLeast(0) / 32767f).coerceIn(0f, 1f)).coerceIn(0.22f, 1f)

/** WhatsApp-style recording panel (SPEC 430) shown in place of the composer row while recording:
 * a top line with the elapsed time (frozen while paused) and the live level bars from [levels],
 * and below it a row with the round trash button (discard), a wide pill that pauses
 * ("Pausa") or resumes ("Riprendi") and the round green send button (stop and stage).
 * All state lives in the caller; this only draws and reports taps. While paused the bars stay
 * frozen as the waveform captured so far. Listening back is not offered mid-recording: the
 * encoder's file is not finalised until it stops, so playback happens in [VoiceNoteReviewRow]
 * right after Send. */
@Composable
internal fun VoiceRecordingPanel(
    elapsedMillis: Long,
    levels: FloatArray,
    isPaused: Boolean,
    onTogglePause: () -> Unit,
    onDiscard: () -> Unit,
    onSend: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val dotScale by animateFloatAsState(
        targetValue = if (isPaused) 0.6f else 0.7f + 0.3f * (levels.lastOrNull() ?: 0f),
        animationSpec = tween(RECORDING_POLL_INTERVAL_MILLIS.toInt()), label = "recording-dot",
    )
    val recordingDescription = stringResource(Res.string.recording_in_progress_cd)
    Column(modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 6.dp).semantics { contentDescription = recordingDescription },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Box(Modifier.size(12.dp).scale(dotScale).clip(CircleShape).background(c.rose.copy(alpha = if (isPaused) 0.5f else 1f)))
            Text(formatDuration(elapsedMillis), style = BrainType.mono.copy(fontSize = 15.sp), color = c.t1)
            WaveformBars(
                waveform = levels, playedFraction = 1f, fg = if (isPaused) c.t3 else c.rose, onSeek = {},
                modifier = Modifier.weight(1f).height(28.dp),
            )
        }
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            IconButton(
                onClick = onDiscard,
                modifier = Modifier.size(48.dp).clip(CircleShape).background(c.rose.copy(alpha = 0.16f)),
            ) {
                Icon(Icons.Rounded.Delete, contentDescription = stringResource(Res.string.discard_voice_note_cd), tint = c.rose)
            }
            val pillBg = if (isPaused) VoicePausedPillGreen else c.s2
            val pillFg = if (isPaused) VoicePausedPillText else c.t1
            val pillLabel = stringResource(if (isPaused) Res.string.recording_resume_label else Res.string.recording_pause_label)
            Row(
                Modifier.weight(1f).height(48.dp).clip(RoundedCornerShape(24.dp)).background(pillBg)
                    .clickable(role = Role.Button, onClick = onTogglePause)
                    .semantics { contentDescription = pillLabel },
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center,
            ) {
                Icon(if (isPaused) Icons.Rounded.Mic else Icons.Rounded.Pause, contentDescription = null, tint = pillFg, modifier = Modifier.size(20.dp))
                Spacer(Modifier.width(8.dp))
                Text(pillLabel, style = BrainType.body, color = pillFg)
            }
            IconButton(
                onClick = onSend,
                modifier = Modifier.size(48.dp).clip(CircleShape).background(VoiceSendGreen),
            ) {
                Icon(Icons.Rounded.ArrowUpward, contentDescription = stringResource(Res.string.recording_send_cd), tint = Color.White)
            }
        }
    }
}

// Fixed, theme-independent greens (WhatsApp-like, contrast checked against white / dark-green text).
private val VoiceSendGreen = Color(0xFF1B8A4B)
private val VoicePausedPillGreen = Color(0xFFD6F0DD)
private val VoicePausedPillText = Color(0xFF14532D)

/** The WhatsApp-style "review before send" row for a just-finished, staged recording (feature
 * request, Part B — the request's own primary ask: "you get to choose whether to send it,
 * delete it... possibly listen to it again before sending"). Reuses the EXACT same
 * playback mechanism as a received voice note's own bubble — [AudioPlaybackController] already
 * plays from a plain local [java.io.File] (see that class's own doc: that is exactly what a
 * staged, not-yet-uploaded recording already is), and [WaveformExtractor]/[WaveformBars] decode
 * and render it the same way [AudioBubble] does for a finished, downloaded one — no second player
 * or waveform renderer built for this. */
@Composable
internal fun VoiceNoteReviewRow(
    staged: StagedVoiceNote,
    audioController: AudioPlaybackController,
    onDiscard: () -> Unit,
    onSend: () -> Unit,
    /** Continue recording on top of this note; `null` hides the button (previews). */
    onResume: (() -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    var waveform by remember(staged.file) { mutableStateOf<FloatArray?>(null) }
    LaunchedEffect(staged.file) { waveform = WaveformExtractor.extract(staged.file) }
    val isThis = audioController.playingEventId == STAGED_VOICE_NOTE_EVENT_ID
    val durationMillis = if (isThis && audioController.durationMillis > 0) audioController.durationMillis else staged.durationMillis.toInt()
    val positionMillis = if (isThis) audioController.positionMillis else 0
    val playedFraction = if (durationMillis > 0) (positionMillis.toFloat() / durationMillis).coerceIn(0f, 1f) else 0f

    Column(modifier) {
    if (staged.interrupted) {
        // SPEC 496: the recording was cut short by something other than the owner; nothing was lost.
        Text(
            stringResource(Res.string.voice_draft_interrupted),
            color = c.t2, style = BrainType.meta,
            modifier = Modifier.padding(start = 4.dp, bottom = 6.dp),
        )
    }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        IconButton(
            onClick = onDiscard,
            modifier = Modifier.size(48.dp).clip(CircleShape).background(c.s2),
        ) {
            Icon(Icons.Rounded.Delete, contentDescription = stringResource(Res.string.discard_voice_note_cd), tint = c.rose)
        }
        if (onResume != null) {
            IconButton(
                onClick = onResume,
                modifier = Modifier.size(48.dp).clip(CircleShape).background(c.s2),
            ) {
                Icon(Icons.Rounded.Mic, contentDescription = stringResource(Res.string.voice_draft_resume_cd), tint = c.t1)
            }
        }
        Box(
            Modifier.weight(1f).heightIn(min = 46.dp).clip(RoundedCornerShape(23.dp)).background(c.s2)
                .padding(horizontal = 10.dp, vertical = 8.dp),
            contentAlignment = Alignment.CenterStart,
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                IconButton(
                    onClick = { audioController.toggle(STAGED_VOICE_NOTE_EVENT_ID, staged.file) },
                    modifier = Modifier.size(32.dp).clip(CircleShape).background(c.t1),
                ) {
                    if (isThis && audioController.isPlaying) {
                        Icon(Icons.Rounded.Pause, contentDescription = stringResource(Res.string.audio_pause), tint = c.bg)
                    } else {
                        Icon(Icons.Rounded.PlayArrow, contentDescription = stringResource(Res.string.audio_play), tint = c.bg)
                    }
                }
                WaveformBars(
                    waveform = waveform, playedFraction = playedFraction, fg = c.t1,
                    onSeek = { fraction -> if (isThis && durationMillis > 0) audioController.seekTo((fraction * durationMillis).toInt()) },
                    modifier = Modifier.weight(1f).height(28.dp),
                )
                Text(
                    formatDuration(if (isThis && audioController.isPlaying) (durationMillis - positionMillis).toLong() else durationMillis.toLong()),
                    style = BrainType.mono.copy(fontSize = 10.sp), color = c.t2,
                )
            }
        }
        ComposerCircleButton(
            onClick = onSend,
        ) {
            Icon(Icons.Rounded.ArrowUpward, contentDescription = stringResource(Res.string.send), tint = c.bg)
        }
    }
    }
}
