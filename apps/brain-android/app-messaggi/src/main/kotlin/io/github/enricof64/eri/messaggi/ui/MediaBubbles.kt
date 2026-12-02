// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.SystemClock
import android.util.Log
import android.view.HapticFeedbackConstants
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.drag
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.GridOn
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Subtitles
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.PlainTooltip
import androidx.compose.material3.TooltipBox
import androidx.compose.material3.TooltipDefaults
import androidx.compose.material3.rememberTooltipState
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.graphics.createBitmap
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.PdfThumbnailLoader
import io.github.enricof64.eri.messaggi.data.StaticMapLoader
import io.github.enricof64.eri.messaggi.data.WaveformExtractor
import io.github.enricof64.eri.messaggi.data.formatGeoCoordinate
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.fileDisplayName
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode
import java.io.File
import java.util.concurrent.TimeUnit
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Text fallback for a media message with nothing (yet) to render — the same placeholder the
 * MVP round used for every media bubble, kept for: [ChatListScreen]'s one-line preview (never a
 * full image/player there), and any media msgtype whose [ChatMessage.mediaUrl] is missing
 * (verified live on a handful of `m.video` events — see [ChatMessage]'s own doc). */
@Composable
fun mediaPreviewText(msg: ChatMessage): String = when (msg.msgtype) {
    "m.image" -> when (msg.sharedLink?.kind) {
        io.github.enricof64.eri.messaggi.domain.SharedLink.Kind.REEL -> stringResource(Res.string.media_reel)
        io.github.enricof64.eri.messaggi.domain.SharedLink.Kind.POST -> stringResource(Res.string.media_post)
        else -> stringResource(Res.string.media_photo)
    }
    "m.video" -> stringResource(if (msg.mediaIsGif) Res.string.media_gif else Res.string.media_video)
    "m.audio" -> if (msg.mediaIsVoice) stringResource(Res.string.media_voice) else stringResource(Res.string.media_audio)
    // Bug fix: prefer the real filename (`content.filename`, see [ChatMessage.fileDisplayName]'s
    // own doc) over the bare `body`, which a live bridge can leave generic/blank.
    "m.file" -> msg.fileDisplayName?.let { "📎 $it" } ?: stringResource(Res.string.media_file)
    "m.location" -> stringResource(Res.string.media_location)
    else -> msg.body
}

private val MEDIA_BUBBLE_WIDTH = 240.dp

/** Image bubble (P1 point 1): a bubble-sized thumbnail, aspect-ratio reserved from
 * [ChatMessage.mediaWidth]/[mediaHeight] BEFORE the bitmap arrives — without this the bubble's
 * height jumps once the thumbnail decodes, shifting every row above it in the `reverseLayout`
 * list (the same family of scroll bug the P3 round already fought once over backfill paging;
 * see [ConversationScreen]'s own doc). Falls back to [mediaPreviewText] if there is no
 * [ChatMessage.mediaUrl] at all, or the thumbnail fetch fails. [fg] is restyle stage 3's bubble
 * foreground (see [ConversationScreen]'s doc: a SENT bubble sits on `t1`, so the fallback text
 * cannot be the screen's default `t1`/`t3` without disappearing) — the image itself sits on its
 * own `s3` tile regardless of side, so only the text/spinner fallback needs it. */
@Composable
fun ImageBubble(msg: ChatMessage, thumbnails: ImageThumbnailLoader, fg: Color, onOpen: (mxcUrl: String) -> Unit) {
    val mxcUrl = msg.mediaUrl
    if (mxcUrl == null) {
        Text(mediaPreviewText(msg), style = BrainType.body, color = fg)
        return
    }
    val c = BrainTheme.colors
    val photoCd = stringResource(Res.string.photo_open_cd)
    val aspect = aspectRatioOf(msg)
    var bitmap by remember(mxcUrl) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(mxcUrl) { mutableStateOf(false) }
    LaunchedEffect(mxcUrl) {
        bitmap = null
        failed = false
        val bytes = thumbnails.load(mxcUrl)
        if (bytes == null) {
            failed = true
        } else {
            bitmap = runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() }.getOrNull()
            if (bitmap == null) failed = true
        }
    }
    Box(
        Modifier.width(MEDIA_BUBBLE_WIDTH).aspectRatio(aspect)
            // DESIGN.md §3 "Image bubble": rounded 14dp inside the bubble (the OUTER bubble shape
            // is its own 20/20/*/* radius, see MessageBubble — this inner radius is deliberately
            // smaller, the same "photo inset inside a rounder frame" look most chat apps use) with
            // 4dp padding, applied by the caller (see MessageBubble's own `.padding(4.dp)` around
            // this composable) rather than here, so [VideoBubble] below can share the same inset.
            .clip(RoundedCornerShape(14.dp)).background(c.s3)
            .clickable(enabled = !failed) { onOpen(mxcUrl) }
            .semantics { contentDescription = photoCd },
        contentAlignment = Alignment.Center,
    ) {
        val current = bitmap
        when {
            current != null -> Image(current, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxWidth())
            failed -> Text(mediaPreviewText(msg), style = BrainType.meta, color = fg)
            else -> CircularProgressIndicator(color = c.aqua, modifier = Modifier.size(24.dp))
        }
    }
}

/** Video bubble (P1 point 3): a static placeholder with a play icon, never a real frame — Synapse
 * does not thumbnail video, and neither bridge's own `com.beeper.room_features` advertises a
 * `thumbnail_url` step for one either (verified live, 2026-11-09; also confirmed directly: a
 * real `m.video` event sampled from this homeserver carries no `info.thumbnail_url` at all).
 * Tapping opens [VideoPlayerDialog] full-screen — no inline playback/controls for this round (not
 * asked for: "va bene aprire un player a schermo intero semplice"). Same 14dp inset as
 * [ImageBubble] (DESIGN.md §3). */
@Composable
fun VideoBubble(msg: ChatMessage, onOpen: (mxcUrl: String) -> Unit) {
    val mxcUrl = msg.mediaUrl
    if (mxcUrl == null) {
        Text(mediaPreviewText(msg), style = BrainType.body)
        return
    }
    val c = BrainTheme.colors
    val aspect = aspectRatioOf(msg)
    Box(
        Modifier.width(MEDIA_BUBBLE_WIDTH).aspectRatio(aspect).clip(RoundedCornerShape(14.dp)).background(c.s3)
            .clickable { onOpen(mxcUrl) },
        contentAlignment = Alignment.Center,
    ) {
        Icon(Icons.Rounded.Videocam, contentDescription = stringResource(Res.string.media_video), tint = c.t2, modifier = Modifier.size(36.dp))
        msg.mediaDurationMillis?.let { duration ->
            Text(
                formatDuration(duration), style = BrainType.meta, color = c.t1,
                modifier = Modifier.align(Alignment.BottomEnd).padding(6.dp)
                    .clip(RoundedCornerShape(4.dp)).background(c.bg.copy(alpha = 0.6f)).padding(horizontal = 4.dp),
            )
        }
    }
}

/** Inline audio/voice-note player (P1 points 2/5, restyled stage 3 DESIGN.md §3 "Voice message
 * bubble"): 250dp wide, a 38dp play button colour-inverted from the bubble ([fg]/[bubbleBg] — see
 * [ConversationScreen]'s doc on why a sent bubble's own accent would otherwise vanish against its
 * `t1` background), a REAL 28-bar waveform ([WaveformExtractor], not a flat/fake bar — see that
 * class's own doc for why a plausible-but-fake one would be worse than the honest flat fallback),
 * a duration that counts down while playing. Downloads the file to [MediaFileCache] first (see
 * that class's doc on why — this homeserver does not support `Range`, so a local file is what
 * makes dragging the bar/decoding PCM actually work) — the controls are disabled with a small
 * spinner until that finishes. [controller] is one shared player for the whole screen (see its own
 * doc): starting this bubble stops whichever other one was playing.
 *
 * SPEC §411: «Trascrivi»/«Riassumi» are NOT in this bubble any more: two round icon buttons beside it
 * ([VoiceAiActions]); [aiState] still renders the transcript and/or summary block under the controls, in
 * the bubble's own [fg] at
 * reduced opacity (never the screen's default `t2`/`t3`, which disappear on a sent `t1` bubble —
 * same reasoning [fg] itself already documents). */
@Composable
fun AudioBubble(
    msg: ChatMessage, mediaFiles: MediaFileCache, controller: AudioPlaybackController, fg: Color, bubbleBg: Color,
    aiState: MessageAiState,
    onTranscribe: () -> Unit,
    onSummarize: () -> Unit,
    /** DESIGN.md §4 (restyle stage 5): 300dp on the Fold chat pane instead of the phone's 250dp —
     * see [ConversationScreen]'s own `voiceBubbleWidth` doc for why this is computed once by the
     * caller rather than read off a width class in here. */
    width: Dp = VOICE_BUBBLE_WIDTH,
) {
    val mxcUrl = msg.mediaUrl
    if (mxcUrl == null) {
        Text(mediaPreviewText(msg), style = BrainType.body, color = fg)
        return
    }
    val c = BrainTheme.colors
    var file by remember(mxcUrl) { mutableStateOf<File?>(null) }
    var failed by remember(mxcUrl) { mutableStateOf(false) }
    LaunchedEffect(mxcUrl) {
        // Fetched as soon as the bubble composes (= visible in the list), so by the time of the tap the
        // file is normally a cache hit. The cost is logged to tell a hit from a download (tag VoiceLatency).
        val hit = mediaFiles.cachedFileFor(mxcUrl) != null
        val t0 = SystemClock.elapsedRealtime()
        file = mediaFiles.fileFor(mxcUrl)
        Log.i("VoiceLatency", "file ${if (hit) "cache hit" else "download"} in ${SystemClock.elapsedRealtime() - t0}ms (${msg.mediaSizeBytes ?: -1} bytes)")
        if (file == null) failed = true
    }
    // `null` while decoding, OR on a file WaveformExtractor genuinely could not decode — the
    // flat bar in [WaveformBars] below is the deliberate fallback for BOTH cases, never a fake
    // interpolation (see that function's own doc and WaveformExtractor's own doc on why a
    // plausible-looking fake would be worse than this).
    var waveform by remember(mxcUrl) { mutableStateOf<FloatArray?>(null) }
    LaunchedEffect(file) {
        val f = file ?: return@LaunchedEffect
        waveform = WaveformExtractor.extract(f)
    }
    val isThis = controller.playingEventId == msg.eventId
    val durationMillis = if (isThis && controller.durationMillis > 0) controller.durationMillis else (msg.mediaDurationMillis?.toInt() ?: 0)
    val positionMillis = if (isThis) controller.positionMillis else 0
    val playedFraction = if (durationMillis > 0) (positionMillis.toFloat() / durationMillis).coerceIn(0f, 1f) else 0f

    val doneState = aiState as? MessageAiState.Done
    val view = LocalView.current
    // SPEC §411: ONE compact row (play, waveform, time, speed chip); «Trascrivi»/«Riassumi» are the two
    // round side buttons beside the bubble ([VoiceAiActions]), the transcript/summary text stays below.
    Column(Modifier.widthIn(max = width).fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            // Colour-inverted play button (DESIGN.md §3): the bubble's own background becomes the
            // button's fill, and [fg] (the bubble's text colour) becomes the button's icon colour
            // on it.
            // A plain Box, not an IconButton: IconButton adds the 48dp minimum touch target around its 40dp
            // content, which drew the disc ~5dp above its layout box so it ran into the time label below.
            Box(
                modifier = Modifier.size(VOICE_PLAY_BUTTON_SIZE).clip(CircleShape).background(fg)
                    .clickable(enabled = file != null, role = Role.Button) { file?.let { controller.toggle(msg.eventId, it, msg.senderName.takeIf { n -> n.isNotBlank() }) } },
                contentAlignment = Alignment.Center,
            ) {
                when {
                    file == null && !failed -> CircularProgressIndicator(color = bubbleBg, modifier = Modifier.size(18.dp))
                    isThis && controller.isPlaying -> Icon(Icons.Rounded.Pause, contentDescription = stringResource(Res.string.audio_pause), tint = bubbleBg, modifier = Modifier.size(24.dp))
                    else -> Icon(Icons.Rounded.PlayArrow, contentDescription = stringResource(Res.string.audio_play), tint = bubbleBg, modifier = Modifier.size(24.dp))
                }
            }
            // The scrubber: bars stay inside the row height, with a visible handle.
            WaveformBars(
                waveform = waveform, playedFraction = playedFraction, fg = fg,
                onSeek = { fraction ->
                    if (isThis && durationMillis > 0) controller.seekTo((fraction * durationMillis).toInt())
                },
                modifier = Modifier.weight(1f).height(VOICE_PLAY_BUTTON_SIZE),
                showHandle = isThis, barInset = 4.dp,
            )
            Text(
                // Idle bubbles show just the length; «elapsed / total» only on the loaded one.
                if (isThis) voiceTimeLabel(positionMillis.toLong(), durationMillis.toLong()) else formatDuration(durationMillis.toLong()),
                style = BrainType.mono.copy(fontSize = 11.sp), color = fg.copy(alpha = 0.7f), maxLines = 1,
            )
            // WhatsApp-style playback speed, on the loaded bubble only (playing OR paused): cycles the
            // ACTUAL MediaPlayer rate (see AudioPlaybackController.cycleSpeed).
            if (isThis) {
                SpeedChip(
                    label = speedLabel(controller.playbackSpeed), fg = fg,
                    description = stringResource(Res.string.audio_speed_cd, speedLabel(controller.playbackSpeed)),
                    onClick = {
                        view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                        controller.cycleSpeed()
                    },
                )
            }
        }
        val failedFor = (doneState?.failure?.forTranscript ?: true)
        AiFailureLine(
            aiState, if (failedFor) stringResource(Res.string.transcribe_failed) else stringResource(Res.string.summarize_failed), fg,
            Modifier.padding(top = 2.dp),
        )
        if (doneState != null && (doneState.transcript != null || doneState.summary != null)) {
            AiResultBlock(transcript = doneState.transcript, summary = doneState.summary, fg = fg, modifier = Modifier.padding(top = 4.dp))
        }
    }
}

/** Diameter of the two round «Trascrivi»/«Riassumi» buttons beside a voice bubble. */
internal val VOICE_ACTION_SIZE = 40.dp

/**
 * The two icon-only round buttons beside a voice message (SPEC §411): «Trascrivi» and «Riassumi», stacked
 * vertically and centred against the bubble, to its right, for incoming and outgoing alike. Each has a
 * spoken label (contentDescription) and a long-press tooltip with the same words. «Riassumi» is always
 * present: with no transcript yet it transcribes first (see `summarizeVoiceNote`); once a transcript
 * exists it is dimmed and inert only when [voiceSummaryAvailability] says it is too short.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun VoiceAiActions(msg: ChatMessage, aiState: MessageAiState, onTranscribe: () -> Unit, onSummarize: () -> Unit, modifier: Modifier = Modifier) {
    val doneState = aiState as? MessageAiState.Done
    val availability = voiceSummaryAvailability(doneState?.transcript, doneState?.summary)
    val summarizeLabel = stringResource(Res.string.summarize_chip)
    val summarizeDesc = if (availability == VoiceSummaryAvailability.DISABLED_TOO_SHORT) {
        stringResource(Res.string.voice_summarize_unavailable_cd, summarizeLabel, stringResource(Res.string.summarize_too_short))
    } else summarizeLabel
    Column(modifier, verticalArrangement = Arrangement.spacedBy(4.dp), horizontalAlignment = Alignment.CenterHorizontally) {
        VoiceActionButton(
            Icons.Rounded.Subtitles, stringResource(Res.string.transcribe_chip), aiChipStateFor(aiState, true),
            enabled = true, onClick = onTranscribe,
        )
        VoiceActionButton(
            Icons.Rounded.AutoAwesome, summarizeDesc, aiChipStateFor(aiState, false),
            enabled = availability == VoiceSummaryAvailability.ENABLED, onClick = onSummarize,
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun VoiceActionButton(icon: ImageVector, label: String, visual: AiChipVisualState, enabled: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val clickable = enabled && visual != AiChipVisualState.LOADING
    val alpha = when {
        !enabled -> 0.38f
        visual == AiChipVisualState.DONE -> 0.55f
        else -> 1f
    }
    TooltipBox(
        positionProvider = TooltipDefaults.rememberPlainTooltipPositionProvider(),
        tooltip = { PlainTooltip { Text(label) } },
        state = rememberTooltipState(),
    ) {
        Box(
            Modifier.size(VOICE_ACTION_SIZE).clip(CircleShape).background(c.s2).border(1.dp, c.line, CircleShape)
                .clickable(enabled = clickable, role = Role.Button, onClickLabel = label, onClick = onClick)
                .semantics { contentDescription = label },
            contentAlignment = Alignment.Center,
        ) {
            if (visual == AiChipVisualState.LOADING) {
                CircularProgressIndicator(color = c.t1, strokeWidth = 1.5.dp, modifier = Modifier.size(16.dp))
            } else {
                Icon(icon, contentDescription = null, tint = (if (visual == AiChipVisualState.FAILED) c.rose else c.t1).copy(alpha = alpha), modifier = Modifier.size(20.dp))
            }
        }
    }
}

/** The play/pause button of a voice note: 40 dp (compact, SPEC §411). */
internal val VOICE_PLAY_BUTTON_SIZE = 40.dp

/** «0:12 / 0:45»; with no known total just the elapsed part. */
internal fun voiceTimeLabel(positionMillis: Long, durationMillis: Long): String =
    if (durationMillis > 0) "${formatDuration(positionMillis)} / ${formatDuration(durationMillis)}" else formatDuration(positionMillis)

/** The playback-speed pill: visible chip ~30 dp tall, hit area at least 48x48 dp ([minimumInteractiveComponentSize]). */
@Composable
internal fun SpeedChip(label: String, fg: Color, description: String, onClick: () -> Unit) {
    Box(
        Modifier.minimumInteractiveComponentSize().clip(CircleShape)
            .clickable(role = Role.Button, onClickLabel = description, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Box(
            Modifier.defaultMinSize(minWidth = 48.dp, minHeight = 30.dp).clip(CircleShape).background(fg.copy(alpha = 0.16f)),
            contentAlignment = Alignment.Center,
        ) {
            Text(label, style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = fg, modifier = Modifier.padding(horizontal = 12.dp))
        }
    }
}

/** Phone default (DESIGN.md §3) — `internal`, not `private`: [ConversationScreen] reads it
 * directly for its own width-class-aware `voiceBubbleWidth` default (DESIGN.md §4, restyle
 * stage 5). */
internal val VOICE_BUBBLE_WIDTH = 250.dp

/** Fewer words than this in a transcript make «Riassumi» dimmed and inert (SPEC §411): a 10-word note
 * is not worth summarising. Applied the same way to every voice message, whatever the chat or direction. */
internal const val MIN_SUMMARY_TRANSCRIPT_WORDS = 15

enum class VoiceSummaryAvailability { ENABLED, DISABLED_TOO_SHORT }

/**
 * SPEC §411. «Riassumi» is NEVER hidden on a voice message. Root cause of the old «sometimes I don't have
 * it»: with no transcript yet it only showed for notes of 30 s or more by `info.duration` (bridged notes
 * often carry none), then needed 60+ characters of transcript. Now: no transcript yet (length unknown) or
 * a summary exists, enabled (the tap transcribes first); a transcript of [MIN_SUMMARY_TRANSCRIPT_WORDS]
 * words or more, enabled; a shorter transcript, [VoiceSummaryAvailability.DISABLED_TOO_SHORT].
 */
fun voiceSummaryAvailability(transcript: String?, summary: String? = null): VoiceSummaryAvailability = when {
    summary != null -> VoiceSummaryAvailability.ENABLED
    transcript.isNullOrBlank() -> VoiceSummaryAvailability.ENABLED
    transcript.trim().split(Regex("\\s+")).size >= MIN_SUMMARY_TRANSCRIPT_WORDS -> VoiceSummaryAvailability.ENABLED
    else -> VoiceSummaryAvailability.DISABLED_TOO_SHORT
}

/** Visual state of one "AI chip" (Trascrivi/Riassumi — see [AiChip]), derived from the message's
 * single [MessageAiState] relative to WHICH of the two actions this particular chip represents.
 * Deliberate simplification: a [MessageAiState.Loading] shows BOTH chips as loading even though
 * only one action is actually in flight for a given message (there is only ever one in-flight job
 * per message — see [ConversationViewModel]'s own debounce) — a plain "ERI is working on this
 * message" read, rather than tracking two independent loading flags for a state that collapses
 * back into one [MessageAiState.Done] either way. */
internal enum class AiChipVisualState { IDLE, LOADING, DONE, FAILED }

internal fun aiChipStateFor(state: MessageAiState, forTranscript: Boolean): AiChipVisualState = when (state) {
    MessageAiState.Idle -> AiChipVisualState.IDLE
    MessageAiState.Loading -> AiChipVisualState.LOADING
    is MessageAiState.Done -> when {
        state.busy -> AiChipVisualState.LOADING
        state.failure != null && state.failure.forTranscript == forTranscript -> AiChipVisualState.FAILED
        (if (forTranscript) state.transcript else state.summary) != null -> AiChipVisualState.DONE
        else -> AiChipVisualState.IDLE
    }
    is MessageAiState.Failed -> AiChipVisualState.FAILED
}

/** One "Trascrivi"/"Riassumi" chip (roadmap item 5) — a small tappable label under a bubble, same
 * 60%-opacity-on-[fg] treatment the original always-unavailable "Trascrivi" chip already used
 * (DESIGN.md's monochrome-with-sparse-accent rule: no new colour for this either). [onClick] is
 * disabled while this chip reads as [AiChipVisualState.LOADING] (the ViewModel's own debounce
 * already ignores a redundant tap, this just also stops the ripple/visual affordance from
 * suggesting one would do anything). A failure swaps the label for [failedLabel] — EXCEPT the
 * specific `no_profile`/`no_token` [BrainApiException] codes (ERI linking is optional in this
 * app, SPEC §0): those get [needsProfileLabel] instead, a clearer "there is nothing wrong, you
 * just haven't connected ERI" hint rather than a generic failure. Tapping a failed chip again
 * simply retries the same action — no separate "retry" copy needed either way. */
@Composable
internal fun AiChip(
    label: String, loadingLabel: String, failedLabel: String, state: MessageAiState, forTranscript: Boolean, fg: Color, onClick: () -> Unit,
    enabled: Boolean = true,
) {
    val visual = aiChipStateFor(state, forTranscript)
    val text = when (visual) {
        AiChipVisualState.LOADING -> loadingLabel
        // The sentence about the failure is NOT inside the pill (it wrapped and squashed its sibling): the pill
        // keeps its short label (tap = retry) and [AiFailureLine] shows the reason on its own line.
        AiChipVisualState.FAILED, AiChipVisualState.DONE, AiChipVisualState.IDLE -> label
    }
    val clickable = enabled && visual != AiChipVisualState.LOADING
    // A pill (36 dp tall, outlined in the bubble's own colour — no new colour), dimmed when disabled/done.
    val alpha = when {
        !enabled -> 0.38f
        visual == AiChipVisualState.DONE -> 0.55f
        else -> 0.85f
    }
    Row(
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
        modifier = Modifier.defaultMinSize(minHeight = 36.dp).clip(CircleShape)
            .border(1.dp, fg.copy(alpha = alpha * 0.4f), CircleShape)
            .clickable(enabled = clickable, role = Role.Button, onClick = onClick)
            .padding(horizontal = 12.dp),
    ) {
        if (visual == AiChipVisualState.LOADING) {
            CircularProgressIndicator(color = fg, strokeWidth = 1.5.dp, modifier = Modifier.size(12.dp))
        }
        Text(text, style = BrainType.label, color = fg.copy(alpha = alpha))
    }
}

/** The failure sentence under the chips (`null` when nothing failed): «needs an ERI profile» for the
 * `no_profile`/`no_token` codes, otherwise [failedLabel]. */
internal fun aiFailureText(state: MessageAiState, failedLabel: String, needsProfileLabel: String): String? {
    val code = (state as? MessageAiState.Failed)?.code ?: (state as? MessageAiState.Done)?.failure?.code ?: return null
    return if (code == "no_profile" || code == "no_token") needsProfileLabel else failedLabel
}

@Composable
internal fun AiFailureLine(state: MessageAiState, failedLabel: String, fg: Color, modifier: Modifier = Modifier) {
    val text = aiFailureText(state, failedLabel, stringResource(Res.string.ai_feature_needs_eri_profile)) ?: return
    Text(text, style = BrainType.meta, color = fg.copy(alpha = 0.7f), modifier = modifier)
}

/** The transcript and/or summary text under a bubble (roadmap item 5, both [AudioBubble] and the
 * long-text-message chip in [ConversationScreen]'s own `MessageBubble`) — a visually subordinate
 * block, separated from whatever is above it by a thin 1dp [fg]-at-15%-opacity divider (never a
 * new colour), the text itself at [fg]-at-85%-opacity (readable, but clearly secondary to the
 * bubble's own primary text/controls at full [fg]). A summary (if both are present) gets its own
 * leading divider too, so it reads as a second, separate block under the transcript rather than
 * a continuation of it. */
@Composable
internal fun AiResultBlock(transcript: String?, summary: String?, fg: Color, modifier: Modifier = Modifier) {
    Column(modifier) {
        if (transcript != null) {
            Box(Modifier.fillMaxWidth().padding(vertical = 4.dp).height(1.dp).background(fg.copy(alpha = 0.15f)))
            Text(transcript, style = BrainType.bodySmall, color = fg.copy(alpha = 0.85f))
        }
        if (summary != null) {
            Box(Modifier.fillMaxWidth().padding(vertical = 4.dp).height(1.dp).background(fg.copy(alpha = 0.15f)))
            Text(summary, style = BrainType.bodySmall, color = fg.copy(alpha = 0.85f), fontStyle = FontStyle.Italic)
        }
    }
}

/** 28 amplitude bars (DESIGN.md §3) — [waveform] is `null` while [AudioBubble] is still decoding
 * (or could not decode at all: [WaveformExtractor] returning `null` on genuine failure), in which
 * case every bar renders at a flat 35%-height placeholder instead of a fabricated shape; a real
 * [waveform] draws each bar at its own decoded height. Either way, a bar at index `i / 28` of
 * [playedFraction] through the array is drawn at full [fg] opacity, the rest at 35% (DESIGN.md:
 * "played bars 100%, unplayed bars 35%"). Tap/drag anywhere on the row seeks — this REPLACES the
 * old `Slider` (DESIGN.md's own bar IS the scrub control, there is no separate one).
 *
 * `internal`, not `private`: [ConversationScreen]'s own voice-note review step (feature request,
 * Part B) reuses this exact bar-rendering style for a staged, not-yet-sent recording — same
 * established look as every received voice note's bubble, not a second one invented for this. */
@Composable
internal fun WaveformBars(
    waveform: FloatArray?, playedFraction: Float, fg: Color, onSeek: (Float) -> Unit, modifier: Modifier = Modifier,
    /** A round seek handle at the playing position (the scrubber is easier to find and grab). */
    showHandle: Boolean = false,
    /** Vertical room kept free above/below the bars: the hit area can be taller than the drawing. */
    barInset: Dp = 0.dp,
) {
    val barCount = WaveformExtractor.BAR_COUNT
    val heights = waveform ?: FloatArray(barCount) { 0.35f }
    val playedBars = (playedFraction * barCount).toInt()
    // pointerInput(Unit) keeps its first lambda forever: without this the drag would call an onSeek that
    // captured the state of the first composition (not playing yet) and never seek.
    val currentOnSeek by rememberUpdatedState(onSeek)
    Canvas(
        // Tap-or-drag anywhere on the row seeks to that fraction (DESIGN.md's own bar IS the
        // scrub control — this REPLACES the old `Slider`). `awaitFirstDown` + `drag` (not
        // `detectTapGestures`/`detectDragGestures` separately) is the standard single-gesture
        // pattern for exactly this "tap OR drag, same handler either way" shape.
        modifier.fillMaxWidth().pointerInput(Unit) {
            awaitEachGesture {
                val down = awaitFirstDown()
                currentOnSeek((down.position.x / size.width).coerceIn(0f, 1f))
                drag(down.id) { change ->
                    currentOnSeek((change.position.x / size.width).coerceIn(0f, 1f))
                    change.consume()
                }
            }
        },
    ) {
        val barWidth = size.width / (barCount * 2 - 1)
        val barsHeight = (size.height - 2 * barInset.toPx()).coerceAtLeast(1f)
        for (i in 0 until barCount) {
            val h = (heights.getOrElse(i) { 0.35f }).coerceIn(0.05f, 1f) * barsHeight
            val alpha = if (i < playedBars) 1f else 0.35f
            drawRoundRect(
                color = fg.copy(alpha = alpha),
                topLeft = Offset(x = i * barWidth * 2, y = (size.height - h) / 2),
                size = Size(barWidth, h),
                cornerRadius = CornerRadius(barWidth / 2, barWidth / 2),
            )
        }
        if (showHandle) {
            val r = 6.dp.toPx()
            drawCircle(color = fg, radius = r, center = Offset(x = (playedFraction * size.width).coerceIn(r, size.width - r), y = size.height / 2))
        }
    }
}

/** A location message (P1 point 6, extended 2026-11-11 to show a map thumbnail — product owner
 * himself, explicit request, both directions: RECEIVED from someone else and SENT by the owner
 * himself go through this SAME composable, reading [ChatMessage.geoUri] either way, no
 * special-casing — see that field's own doc).
 *
 * This does NOT reverse the app's earlier "niente Google Maps/osmdroid-heavy widget inside a chat
 * bubble" decision (what this doc used to say, half-stated): that was specifically against a
 * LIVE, interactive map widget — e.g. a real `osmdroid.MapView`, GL-backed and expensive to
 * instantiate once per bubble inside a scrolling `LazyColumn` — never against OpenStreetMap as a
 * data source. A static PNG thumbnail is exactly as cheap as any other media bubble's image: same
 * fetch-bytes → `BitmapFactory` → `ImageBitmap` shape [ImageBubble] already uses, same bounded-LRU
 * caching (see [StaticMapLoader]), rendered once and never redrawn. A live, pannable/zoomable map
 * embedded per bubble would still be the thing to avoid, for the identical performance reason as
 * before — this round changes WHAT counts as "heavy", not the underlying rule.
 *
 * The owner's own words on the data source (verbatim, feature request): "per vedere la mappa usa
 * pure openstreetmap" — public OpenStreetMap tiles/services, no internal/private map-server
 * detour, no "outside coverage" limitation (works anywhere in the world, unlike an earlier,
 * abandoned Italy/France-only internal-server idea).
 *
 * A malformed/unparseable [ChatMessage.geoUri] (should never happen for a real `m.location`
 * event, but never trusted blindly either), a network failure, or a non-image response all fall
 * back to the ORIGINAL plain icon+text rendering — never a crash, never a blank broken-image box
 * (see [StaticMapLoader.load]'s own contract). Tapping the bubble in EITHER state opens the
 * device's Maps app (see [openDeviceMapsApp]). */
@Composable
fun LocationBubble(msg: ChatMessage, fg: Color, staticMaps: StaticMapLoader) {
    val geoUri = msg.geoUri
    val coords = remember(geoUri) { geoUri?.let(::parseGeoCoordinates) }
    val context = LocalContext.current
    val onTap: () -> Unit = { if (geoUri != null) openDeviceMapsApp(context, geoUri, coords) }

    if (coords == null) {
        LocationFallbackRow(geoUri, fg, clickable = geoUri != null, onClick = onTap)
        return
    }
    val (lat, lon) = coords
    val c = BrainTheme.colors
    var bitmap by remember(geoUri) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(geoUri) { mutableStateOf(false) }
    LaunchedEffect(geoUri) {
        bitmap = null
        failed = false
        val bytes = staticMaps.load(staticMapUrl(lat, lon))
        if (bytes == null) {
            failed = true
        } else {
            bitmap = runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() }.getOrNull()
            if (bitmap == null) failed = true
        }
    }
    if (failed) {
        LocationFallbackRow(geoUri, fg, clickable = true, onClick = onTap)
        return
    }
    Column(Modifier.width(MEDIA_BUBBLE_WIDTH), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Box(
            // Same 14dp inset [ImageBubble] uses for its own thumbnail (DESIGN.md §3) — the map
            // reads as the same visual family as a photo/PDF preview in the same scrollback.
            // Aspect fixed to the exact [MAP_WIDTH_PX]:[MAP_HEIGHT_PX] the request asked for, so
            // `Crop` never has to cut anything — in particular never the provider's own
            // "© Maptoolkit © OSM" attribution baked into the bottom of the image (OSM's licence
            // requires that credit to stay visible, see [staticMapUrl]'s own doc).
            Modifier.fillMaxWidth().aspectRatio(MAP_WIDTH_PX.toFloat() / MAP_HEIGHT_PX)
                .clip(RoundedCornerShape(14.dp)).background(c.s3)
                .clickable(onClick = onTap),
            contentAlignment = Alignment.Center,
        ) {
            val current = bitmap
            if (current != null) {
                Image(current, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxWidth())
                // The pin: staticmap.maptoolkit.net's own `markers=` query param is silently
                // ignored (verified: identical response size with/without it, several syntaxes
                // tried) — drawn here instead, and trivially always correct, because [staticMapUrl]
                // always centres the map on this SAME lat/lon. Offset up by half the icon's own
                // height so the glyph's visual TIP (a `LocationOn` pin narrows to a point at its
                // bottom) sits on the coordinate, not the icon's bounding-box centre.
                Icon(
                    Icons.Rounded.LocationOn, contentDescription = stringResource(Res.string.media_location), tint = c.aqua,
                    modifier = Modifier.size(32.dp).offset(y = (-16).dp),
                )
            } else {
                CircularProgressIndicator(color = c.aqua, modifier = Modifier.size(24.dp))
            }
        }
        LocationFallbackRow(geoUri, fg, clickable = true, onClick = onTap, iconSize = 16.dp, textStyle = BrainType.meta)
    }
}

/** The ORIGINAL icon+text rendering (pre-2026-11-11): used as [LocationBubble]'s fallback when no
 * map thumbnail is shown at all (unparseable/missing [ChatMessage.geoUri], load failure), and
 * reused underneath a successfully loaded map too (a coordinate caption under the thumbnail, same
 * as before — just visually secondary there, [BrainType.meta] rather than [BrainType.body]). */
@Composable
private fun LocationFallbackRow(
    geoUri: String?, fg: Color, clickable: Boolean, onClick: () -> Unit,
    iconSize: Dp = 24.dp, textStyle: TextStyle = BrainType.body,
) {
    Row(
        Modifier.width(MEDIA_BUBBLE_WIDTH).clickable(enabled = clickable, onClick = onClick),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Icon(Icons.Rounded.LocationOn, contentDescription = null, tint = fg, modifier = Modifier.size(iconSize))
        Text(geoUri?.removePrefix("geo:") ?: stringResource(Res.string.media_location), style = textStyle, color = fg)
    }
}

/** Parses lat/lon out of a `geo:` URI (RFC 5870), e.g. `geo:10.12345,20.67890` (invented coordinates, not a real place — privacy-guard: allow) — also tolerates an
 * optional `;u=NN` accuracy parameter and/or a `?q=...` query this app's own [openDeviceMapsApp]
 * can append, by cutting at the first `;` or `?`. A 3-component `lat,lon,alt` URI is handled too
 * (altitude is simply ignored). `null` for anything that does not parse as two valid doubles, or
 * whose values fall outside a real latitude/longitude range — [LocationBubble] then shows its
 * plain fallback rather than ever building a nonsense map URL. `internal`, not `private`: unit-
 * tested directly (this module's convention for anything pure — see [fileKindFor]'s own doc). */
internal fun parseGeoCoordinates(geoUri: String): Pair<Double, Double>? {
    val body = geoUri.removePrefix("geo:").substringBefore(';').substringBefore('?')
    val coords = body.split(',')
    if (coords.size < 2) return null
    val lat = coords[0].trim().toDoubleOrNull() ?: return null
    val lon = coords[1].trim().toDoubleOrNull() ?: return null
    if (lat !in -90.0..90.0 || lon !in -180.0..180.0) return null
    return lat to lon
}

/** A static OSM-based map thumbnail URL, centred and sized on [lat]/[lon] — `internal`, not
 * `private`, for the same reason as [parseGeoCoordinates]. `staticmap.openstreetmap.de` (the
 * service this feature was first scoped against) is gone — confirmed live, 2026-11-11, via a
 * real DNS resolver (`NXDOMAIN` against 8.8.8.8, not just a local lookup failure).
 * `staticmap.maptoolkit.net` is this round's pick instead: also OSM-tile-based (its own image
 * carries an "© OSM" credit), reachable, free, no API key, returns a plain PNG for a plain `GET` —
 * the exact shape [StaticMapLoader] already expects. [formatGeoCoordinate] (not raw
 * `Double.toString`/`"$lat"` interpolation) only matters for a value a human ever formats with the
 * device locale — [lat]/[lon] here come straight from [parseGeoCoordinates]'s `toDoubleOrNull`,
 * which is always locale-invariant, but reusing it keeps one formatting convention for every
 * coordinate this file ever turns into a string, including the ones [openDeviceMapsApp] builds. */
internal fun staticMapUrl(lat: Double, lon: Double): String {
    val latStr = formatGeoCoordinate(lat)
    val lonStr = formatGeoCoordinate(lon)
    return "https://staticmap.maptoolkit.net/?center=$latStr,$lonStr&zoom=$MAP_ZOOM&size=${MAP_WIDTH_PX}x$MAP_HEIGHT_PX"
}

private const val MAP_ZOOM = 15
private const val MAP_WIDTH_PX = 480
private const val MAP_HEIGHT_PX = 240

/** Opens the device's Maps app for a location message — the ONE thing [LocationBubble] never had
 * before this round (verified live: no `clickable`/intent anywhere on the old plain icon+text
 * row). Tries a `geo:` URI WITH a `?q=` query first — plain `geo:lat,lon` opens most map apps
 * centred on the point but WITHOUT a visible pin, `geo:lat,lon?q=lat,lon` additionally asks for a
 * marker, same shape a real incoming WhatsApp location's own deep-link already uses (see
 * `locationMessageContent`'s doc on the `maps.google.com/?q=...` link this mirrors). Never a
 * crash on a device with no app that resolves `geo:` at all (`ActivityNotFoundException` is real,
 * not hypothetical, on a stripped-down/no-Play-Services device — same "niente GMS" world this
 * app's other `ACTION_VIEW` call sites already assume, see [FileOpening]'s own doc): falls back to
 * the plain OpenStreetMap website, which every device's browser can open. */
internal fun openDeviceMapsApp(context: Context, geoUri: String, coords: Pair<Double, Double>?) {
    val primaryUri = if (coords != null) {
        val (lat, lon) = coords
        val latStr = formatGeoCoordinate(lat)
        val lonStr = formatGeoCoordinate(lon)
        "geo:$latStr,$lonStr?q=$latStr,$lonStr"
    } else {
        geoUri
    }
    val openedPrimary = runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(primaryUri))) }.isSuccess
    if (!openedPrimary && coords != null) {
        val (lat, lon) = coords
        val latStr = formatGeoCoordinate(lat)
        val lonStr = formatGeoCoordinate(lon)
        val webUrl = "https://www.openstreetmap.org/?mlat=$latStr&mlon=$lonStr#map=16/$latStr/$lonStr"
        runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(webUrl))) }
    }
}

/** [FileBubble]'s PDF-only preview, see that function's own doc for the download-before-preview
 * decision this implements. [Unavailable] and [Failed] render identically (the same PDF glyph —
 * see [PdfPreviewBox]) but mean different things: [Unavailable] is still tappable (nothing has
 * been tried yet), [Failed] is not (`PdfRenderer` already tried once and choked — on an
 * encrypted/malformed file a retry would only fail the same way again, so this never loops). */
internal sealed interface PdfPreviewStatus {
    data object Unavailable : PdfPreviewStatus
    data object Loading : PdfPreviewStatus
    data class Ready(val bitmap: ImageBitmap) : PdfPreviewStatus
    data object Failed : PdfPreviewStatus
}

/** File/generic attachment bubble (restyle stage 3, Part B point 2): filename, a document-type
 * icon ([fileKindFor]), a human-readable size, and a tap-to-download-then-open action. Does NOT
 * download eagerly on composition the way [AudioBubble] does — [AudioBubble]'s voice notes are
 * small and the whole point of that bubble is inline playback; a generic attachment can be a
 * 50 MB PDF, and downloading one just because the owner scrolled past it would be exactly the kind
 * of surprise data use this app otherwise avoids (see [MediaFileCache]'s own doc on why media
 * download is already opt-in everywhere else: tapping to open a video/image is the opt-in there
 * too, this just makes it explicit for a case where the file is also often much bigger).
 *
 * PDF preview, the one new thing this round adds: a [PdfPreviewBox] rendered ABOVE this same
 * icon/filename/size row, which is untouched — kept exactly as before, including for every
 * non-PDF [FileKind] (Word/Excel/PowerPoint/archives/generic), which this round deliberately does
 * NOT touch: Android has no native renderer for those formats the way `PdfRenderer` exists for
 * PDF, and pulling in a third-party one (e.g. Apache POI, a DOCX/XLSX renderer) just for a chat
 * bubble thumbnail is a heavy dependency this app does not take on. That is a known, deliberate
 * limitation, not an oversight — see the PR description.
 *
 * The download-before-preview decision (the actual hard part of this feature): generating a PDF
 * thumbnail needs the file FULLY downloaded first (`PdfRenderer` opens a real
 * `ParcelFileDescriptor` and reads the cross-reference table, which can sit anywhere in the byte
 * stream — there is no "render from the first few KB" shortcut). A PDF can be the same 50 MB this
 * function's own doc above already calls out, so this bubble must NEVER auto-download one just
 * because it scrolled into view — that would be exactly the silent-bulk-download privacy surprise
 * this class already avoids for the plain "tap to open" action, just worse (every PDF in a chat,
 * not just the one tapped). The chosen compromise:
 *   1. On first composition, check [MediaFileCache.cachedFileFor] — LOCAL ONLY, no network. If the
 *      file is already on disk (the owner opened it earlier, or another bubble for the same event
 *      already fetched it), render the preview for free: zero NEW bytes over the wire.
 *      ([PdfPreviewStatus.Unavailable] -> straight to [PdfPreviewStatus.Loading] without a tap.)
 *   2. Otherwise the preview box shows the SAME PDF glyph the icon already uses, enlarged, as an
 *      explicit "tap here to fetch a preview" affordance — a SEPARATE tap target from the
 *      icon/filename row below it, which keeps its existing "download + open externally" meaning
 *      untouched. Tapping the preview box downloads (via the exact same [MediaFileCache.fileFor]
 *      the row below already uses — so if the row is tapped afterwards, the file is already
 *      local and opens instantly) and renders, but does NOT open the file externally: it is a
 *      preview, not an open action, and the row below stays the one and only way to actually open
 *      it. */
@Composable
fun FileBubble(msg: ChatMessage, mediaFiles: MediaFileCache, pdfThumbnails: PdfThumbnailLoader, fg: Color, onOpen: (file: File, filename: String, mimeType: String?) -> Unit, onFailed: () -> Unit) {
    val mxcUrl = msg.mediaUrl
    if (mxcUrl == null) {
        Text(mediaPreviewText(msg), style = BrainType.body, color = fg)
        return
    }
    var downloading by remember(mxcUrl) { mutableStateOf(false) }
    // Bug fix: prefer the real filename (`content.filename`) over the bare `body`, which a live
    // bridge can leave generic/blank — see [ChatMessage.fileDisplayName]'s own doc.
    val filename = msg.fileDisplayName ?: stringResource(Res.string.media_file)
    val kind = fileKindFor(msg.mediaMimeType, filename)
    val isPdf = kind == FileKind.PDF

    // See this function's own doc: [previewRequested] becomes true either from an explicit tap on
    // [PdfPreviewBox], or automatically (no tap needed) the moment this bubble discovers the file
    // is ALREADY local — either way, exactly one [LaunchedEffect] below reacts to it.
    var previewRequested by remember(mxcUrl) { mutableStateOf(false) }
    var pdfStatus by remember(mxcUrl) { mutableStateOf<PdfPreviewStatus>(PdfPreviewStatus.Unavailable) }
    if (isPdf) {
        LaunchedEffect(mxcUrl) {
            if (mediaFiles.cachedFileFor(mxcUrl) != null) previewRequested = true
        }
        LaunchedEffect(previewRequested) {
            if (!previewRequested) return@LaunchedEffect
            pdfStatus = PdfPreviewStatus.Loading
            val file = mediaFiles.fileFor(mxcUrl)
            pdfStatus = file?.let { f ->
                pdfThumbnails.load(mxcUrl, f)?.let { PdfPreviewStatus.Ready(it.asImageBitmap()) } ?: PdfPreviewStatus.Failed
            } ?: PdfPreviewStatus.Failed
        }
    }

    Column(Modifier.width(MEDIA_BUBBLE_WIDTH), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (isPdf) {
            PdfPreviewBox(status = pdfStatus, onRequestPreview = { previewRequested = true })
        }
        FileInfoRow(filename, humanReadableFileSize(msg.mediaSizeBytes), kind, fg, downloading, onClick = { downloading = true })
    }
    LaunchedEffect(downloading) {
        if (!downloading) return@LaunchedEffect
        val file = mediaFiles.fileFor(mxcUrl)
        downloading = false
        if (file != null) onOpen(file, filename, msg.mediaMimeType) else onFailed()
    }
}

/** [FileBubble]'s icon/filename/size row, unchanged in look from before this round — pulled out
 * into its own composable only so the `@Preview`s below can render it directly underneath a
 * [PdfPreviewBox] without going through a real (network- and `PdfRenderer`-backed) [FileBubble]. */
@Composable
private fun FileInfoRow(filename: String, sizeText: String, kind: FileKind, fg: Color, downloading: Boolean, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth()
            .clickable(enabled = !downloading, onClick = onClick)
            .padding(vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(Modifier.size(38.dp).clip(CircleShape).background(fg.copy(alpha = 0.14f)), contentAlignment = Alignment.Center) {
            if (downloading) {
                CircularProgressIndicator(color = fg, modifier = Modifier.size(18.dp))
            } else {
                Icon(iconFor(kind), contentDescription = null, tint = fg, modifier = Modifier.size(20.dp))
            }
        }
        Column(Modifier.weight(1f)) {
            Text(filename, style = BrainType.bodySmall, color = fg, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(sizeText, style = BrainType.meta, color = fg.copy(alpha = 0.6f))
        }
    }
}

/** The visual half of [FileBubble]'s PDF preview, pulled out as its own stateless composable so
 * it can be driven directly (with a mock [ImageBitmap], never a real rendered PDF page — see this
 * module's `@Preview`s) without needing a real [PdfThumbnailLoader]/[MediaFileCache] download in
 * the preview sandbox. Same 240dp-wide, rounded-14dp, 4dp-inset box [ImageBubble] uses for its own
 * thumbnail (DESIGN.md §3 "Image bubble") — reused here rather than invented fresh, so a PDF
 * preview reads as the same visual family as a photo thumbnail in the same scrollback. */
@Composable
private fun PdfPreviewBox(status: PdfPreviewStatus, onRequestPreview: () -> Unit) {
    val c = BrainTheme.colors
    val clickable = status is PdfPreviewStatus.Unavailable
    Box(
        Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp).aspectRatio(PDF_PREVIEW_ASPECT)
            .clip(RoundedCornerShape(14.dp)).background(c.s3)
            .clickable(enabled = clickable, onClick = onRequestPreview),
        contentAlignment = Alignment.Center,
    ) {
        when (status) {
            is PdfPreviewStatus.Ready -> Image(status.bitmap, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxWidth())
            PdfPreviewStatus.Loading -> CircularProgressIndicator(color = c.aqua, modifier = Modifier.size(24.dp))
            PdfPreviewStatus.Unavailable, PdfPreviewStatus.Failed ->
                Icon(Icons.Rounded.PictureAsPdf, contentDescription = null, tint = c.t2, modifier = Modifier.size(36.dp))
        }
    }
}

/** A4/Letter-ish portrait (210:297 ≈ 0.71) — the real page aspect isn't known until the render
 * finishes, so the box uses a fixed close-enough default rather than resizing visibly once the
 * bitmap arrives (same reasoning as [aspectRatioOf]'s own 3:4 default for an image with no known
 * dimensions yet). */
private const val PDF_PREVIEW_ASPECT = 0.71f

/** A coarse file-kind classification for [FileBubble]'s icon — pure and unit-tested on purpose
 * (unlike [iconFor] below, which returns a Compose [ImageVector] that this module's
 * Robolectric-free unit tests cannot safely construct, see WaveformExtractorTest's own doc on the
 * same limitation). Checked on the declared mimetype FIRST, the extension only as a fallback: the
 * bridge's own `info.mimetype` is more often right than a guess off whatever extension a contact's
 * filename happened to have (or none at all). */
internal enum class FileKind { PDF, SPREADSHEET, DOCUMENT, ARCHIVE, GENERIC }

internal fun fileKindFor(mimeType: String?, filename: String): FileKind {
    val mime = mimeType.orEmpty()
    val ext = filename.substringAfterLast('.', "").lowercase()
    return when {
        mime == "application/pdf" || ext == "pdf" -> FileKind.PDF
        mime.contains("spreadsheet") || mime.contains("ms-excel") || ext in SPREADSHEET_EXTENSIONS -> FileKind.SPREADSHEET
        mime.contains("zip") || mime.contains("compressed") || mime.contains("archive") || ext in ARCHIVE_EXTENSIONS -> FileKind.ARCHIVE
        mime.contains("word") || mime.startsWith("text/") || ext in DOCUMENT_EXTENSIONS -> FileKind.DOCUMENT
        else -> FileKind.GENERIC
    }
}

private val SPREADSHEET_EXTENSIONS = setOf("xls", "xlsx", "csv", "ods")
private val ARCHIVE_EXTENSIONS = setOf("zip", "rar", "7z", "tar", "gz")
private val DOCUMENT_EXTENSIONS = setOf("doc", "docx", "odt", "txt", "rtf")

private fun iconFor(kind: FileKind): ImageVector = when (kind) {
    FileKind.PDF -> Icons.Rounded.PictureAsPdf
    FileKind.SPREADSHEET -> Icons.Rounded.GridOn
    FileKind.DOCUMENT -> Icons.Rounded.Description
    FileKind.ARCHIVE -> Icons.Rounded.Folder
    FileKind.GENERIC -> Icons.Rounded.InsertDriveFile
}

/** `null`/negative -> blank (nothing worth showing rather than a nonsense "-1 B" — matches
 * [ChatMessage.mediaSizeBytes]'s own doc: the bridge does not always know it). Decimal (1000-based)
 * binary-adjacent rounding, same convention Android's own `Formatter.formatShortFileSize` uses —
 * not exact IEC 1024-based KiB/MiB, which would read as pedantic for a chat bubble. Pure/no
 * `android.*` import, unlike [io.github.enricof64.eri.messaggi.data.FileOpening.resolvedMimeType]:
 * this one is unit-tested directly. */
internal fun humanReadableFileSize(bytes: Long?): String {
    if (bytes == null || bytes < 0) return ""
    val kb = 1000.0
    return when {
        bytes < kb -> "$bytes B"
        bytes < kb * kb -> "%.0f KB".format(bytes / kb)
        else -> "%.1f MB".format(bytes / (kb * kb))
    }
}

/** [ChatMessage.mediaWidth]/[mediaHeight] as a width/height ratio for [Modifier.aspectRatio], or
 * a reasonable portrait-photo default (3:4) when the bridge sent neither — verified live: never
 * present for `m.video` on this bridge pair, so the video bubble always falls back to this too. */
private fun aspectRatioOf(msg: ChatMessage): Float {
    val w = msg.mediaWidth
    val h = msg.mediaHeight
    return if (w != null && h != null && w > 0 && h > 0) w.toFloat() / h.toFloat() else 0.75f
}

/** SPEC §707: a video the bridge marked as a GIF: it plays by itself in the bubble, looped, muted, without
 * controls, with a «GIF» badge; a tap opens it full screen ([onOpen]). Under reduced motion, or for a file above
 * [GIF_AUTOPLAY_MAX_BYTES], nothing moves: the first frame (or the plain placeholder) with a play mark, and the
 * tap plays it full screen. The file comes through [MediaFileCache] like every other media (downloaded once). */
@Composable
internal fun GifVideoBubble(msg: ChatMessage, mediaFiles: MediaFileCache, reduceMotion: Boolean, onOpen: (mxcUrl: String) -> Unit) {
    val mxcUrl = msg.mediaUrl
    if (mxcUrl == null) { Text(mediaPreviewText(msg), style = BrainType.body); return }
    val c = BrainTheme.colors
    val badgeCd = stringResource(Res.string.gif_badge)
    val tooBig = (msg.mediaSizeBytes ?: 0L) > GIF_AUTOPLAY_MAX_BYTES
    val still = reduceMotion || tooBig
    var file by remember(mxcUrl) { mutableStateOf<java.io.File?>(null) }
    var firstFrame by remember(mxcUrl) { mutableStateOf<ImageBitmap?>(null) }
    LaunchedEffect(mxcUrl, still) {
        if (tooBig) return@LaunchedEffect
        val f = mediaFiles.fileFor(mxcUrl) ?: return@LaunchedEffect
        if (still) {
            firstFrame = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                runCatching {
                    val r = android.media.MediaMetadataRetriever()
                    try { r.setDataSource(f.absolutePath); r.getFrameAtTime(0)?.asImageBitmap() } finally { r.release() }
                }.getOrNull()
            }
        } else {
            file = f
        }
    }
    Box(
        Modifier.width(240.dp).aspectRatio(aspectRatioOf(msg)).clip(RoundedCornerShape(14.dp)).background(c.s3),
        contentAlignment = Alignment.Center,
    ) {
        val f = file
        val frame = firstFrame
        when {
            f != null -> androidx.compose.ui.viewinterop.AndroidView(
                factory = { ctx ->
                    android.widget.VideoView(ctx).apply {
                        setVideoURI(android.net.Uri.fromFile(f))
                        setOnPreparedListener { mp -> mp.isLooping = true; mp.setVolume(0f, 0f); start() }
                    }
                },
                modifier = Modifier.matchParentSize(),
            )
            frame != null -> Image(frame, contentDescription = null, contentScale = androidx.compose.ui.layout.ContentScale.Crop, modifier = Modifier.matchParentSize())
        }
        if (f == null) Icon(Icons.Rounded.Videocam, contentDescription = null, tint = c.t2, modifier = Modifier.size(36.dp))
        // Transparent layer on top: the VideoView would swallow the tap otherwise.
        Box(Modifier.matchParentSize().clickable { onOpen(mxcUrl) })
        Text(
            badgeCd, style = BrainType.meta, color = c.t1,
            modifier = Modifier.align(Alignment.TopStart).padding(6.dp).clip(RoundedCornerShape(6.dp)).background(c.bg.copy(alpha = 0.65f)).padding(horizontal = 6.dp, vertical = 1.dp),
        )
    }
}

/** A GIF above this size is not played by itself (it would be a long download for a loop). */
private const val GIF_AUTOPLAY_MAX_BYTES = 8L * 1024 * 1024

/** `internal`, not `private`: reused by [ConversationScreen] for both the live recording timer
 * (feature request, Part A — it counts UP there, same mm:ss shape) and the voice-note review
 * step's own duration label (Part B) — one mm:ss formatter for the whole module, never a second
 * one that could drift from this one's rounding. */
internal fun formatDuration(millis: Long): String {
    val totalSeconds = TimeUnit.MILLISECONDS.toSeconds(millis.coerceAtLeast(0))
    val minutes = totalSeconds / 60
    val seconds = totalSeconds % 60
    return "%d:%02d".format(minutes, seconds)
}

// ── `@Preview`s, both themes: a file bubble WITH a PDF thumbnail and one WITHOUT (a non-PDF
// kind, confirming the pre-existing icon+filename+size-only treatment is untouched). A REAL
// rendered PDF page cannot be faked here — there is no actual file on disk in the preview
// sandbox to hand `PdfRenderer`, and `PdfRenderer` itself only ever runs correctly on a real
// device/emulator (same honesty standard as this module's other real-device-only checks, e.g.
// `ProximityRoutingTest`'s own doc). The "with thumbnail" preview below stands in with a solid-
// colour mock [Bitmap] fed straight into [PdfPreviewBox] — it proves the LAYOUT (240dp width,
// 14dp rounding, 4dp inset, placement above [FileInfoRow]) is correct, nothing about
// `PdfRenderer`'s own on-device behaviour. Placeholder strings only ("fattura.pdf"/"88 KB" and
// a generic "documento.docx"), per this repo's privacy-guard convention — never a real person's
// name or a filename that could look tied to one. ──

private fun mockPdfThumbnailBitmap(): ImageBitmap {
    val bitmap = createBitmap(240, 170, Bitmap.Config.ARGB_8888)
    // A plain mid-grey fill — this is a LAYOUT stand-in, not an attempt to look like a real
    // rendered page (see this section's own doc above).
    bitmap.eraseColor(android.graphics.Color.rgb(176, 182, 190))
    return bitmap.asImageBitmap()
}

@Composable
private fun FileBubblePreviewRow(withPdfThumbnail: Boolean) {
    val c = BrainTheme.colors
    Column(Modifier.background(c.bg).padding(16.dp)) {
        Column(Modifier.width(MEDIA_BUBBLE_WIDTH), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (withPdfThumbnail) {
                PdfPreviewBox(status = PdfPreviewStatus.Ready(mockPdfThumbnailBitmap()), onRequestPreview = {})
                FileInfoRow("fattura.pdf", "88 KB", FileKind.PDF, c.t1, downloading = false, onClick = {})
            } else {
                FileInfoRow("documento.docx", "212 KB", FileKind.DOCUMENT, c.t1, downloading = false, onClick = {})
            }
        }
    }
}

@Preview(name = "File — con anteprima PDF — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun FileBubblePdfPreviewDarkPreview() {
    BrainTheme(ThemeMode.DARK) { FileBubblePreviewRow(withPdfThumbnail = true) }
}

@Preview(name = "File — con anteprima PDF — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun FileBubblePdfPreviewLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { FileBubblePreviewRow(withPdfThumbnail = true) }
}

@Preview(name = "File — non-PDF, invariato — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun FileBubbleNonPdfPreviewDarkPreview() {
    BrainTheme(ThemeMode.DARK) { FileBubblePreviewRow(withPdfThumbnail = false) }
}

@Preview(name = "File — non-PDF, invariato — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun FileBubbleNonPdfPreviewLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { FileBubblePreviewRow(withPdfThumbnail = false) }
}

@Preview(name = "Voice side buttons — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun VoiceAiActionsLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { VoiceAiActions(previewVoiceMessage, MessageAiState.Idle, {}, {}, Modifier.padding(8.dp)) }
}

@Preview(name = "Voice side buttons — dark, transcribed", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun VoiceAiActionsDarkPreview() {
    BrainTheme(ThemeMode.DARK) {
        VoiceAiActions(previewVoiceMessage, MessageAiState.Done(transcript = "ciao a tutti"), {}, {}, Modifier.padding(8.dp))
    }
}

private val previewVoiceMessage = ChatMessage(
    eventId = "\$preview", roomId = "!preview:example.org", sender = "@alice:example.org", senderName = "Alice", body = "voice",
    timestampMillis = 0L, mine = false, msgtype = "m.audio", mediaUrl = "mxc://example.org/preview",
)
