package io.github.enricof64.eri.messaggi.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.drag
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.GridOn
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.CircularProgressIndicator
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
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.WaveformExtractor
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.io.File
import java.util.concurrent.TimeUnit

/** Text fallback for a media message with nothing (yet) to render — the same placeholder the
 * MVP round used for every media bubble, kept for: [ChatListScreen]'s one-line preview (never a
 * full image/player there), and any media msgtype whose [ChatMessage.mediaUrl] is missing
 * (verified live on a handful of `m.video` events — see [ChatMessage]'s own doc). */
@Composable
fun mediaPreviewText(msg: ChatMessage): String = when (msg.msgtype) {
    "m.image" -> stringResource(R.string.media_photo)
    "m.video" -> stringResource(R.string.media_video)
    "m.audio" -> if (msg.mediaIsVoice) stringResource(R.string.media_voice) else stringResource(R.string.media_audio)
    "m.file" -> if (msg.body.isNotBlank()) "📎 ${msg.body}" else stringResource(R.string.media_file)
    "m.location" -> stringResource(R.string.media_location)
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
            .clickable(enabled = !failed) { onOpen(mxcUrl) },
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
        Icon(Icons.Rounded.Videocam, contentDescription = stringResource(R.string.media_video), tint = c.t2, modifier = Modifier.size(36.dp))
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
 * a duration that counts down while playing, and a "Trascrivi" chip wired as a clear "not yet
 * available" state (no transcription endpoint exists for chat messages today — see
 * [ConversationScreen]'s own doc / the PR description for the reasoning, and the separate planned
 * round this is NOT). Downloads the file to [MediaFileCache] first (see that class's doc on why —
 * this homeserver does not support `Range`, so a local file is what makes dragging the bar/decoding
 * PCM actually work) — the controls are disabled with a small spinner until that finishes.
 * [controller] is one shared player for the whole screen (see its own doc): starting this bubble
 * stops whichever other one was playing. */
@Composable
fun AudioBubble(
    msg: ChatMessage, mediaFiles: MediaFileCache, controller: AudioPlaybackController, fg: Color, bubbleBg: Color,
    onTranscribeUnavailable: () -> Unit,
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
        file = mediaFiles.fileFor(mxcUrl)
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

    Column(Modifier.width(width)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            // Colour-inverted play button (DESIGN.md §3): the bubble's own background becomes the
            // button's fill, and [fg] (the bubble's text colour) becomes the button's icon colour
            // on it — on a received (`s1`) bubble that is a dark-on-light circle, on a sent (`t1`)
            // bubble a light-on-dark one, exactly swapped either way.
            IconButton(
                onClick = { file?.let { controller.toggle(msg.eventId, it) } },
                enabled = file != null,
                modifier = Modifier.size(38.dp).clip(CircleShape).background(fg),
            ) {
                when {
                    file == null && !failed -> CircularProgressIndicator(color = bubbleBg, modifier = Modifier.size(16.dp))
                    isThis && controller.isPlaying -> Icon(Icons.Rounded.Pause, contentDescription = stringResource(R.string.audio_pause), tint = bubbleBg)
                    else -> Icon(Icons.Rounded.PlayArrow, contentDescription = stringResource(R.string.audio_play), tint = bubbleBg)
                }
            }
            WaveformBars(
                waveform = waveform, playedFraction = playedFraction, fg = fg,
                onSeek = { fraction ->
                    if (isThis && durationMillis > 0) controller.seekTo((fraction * durationMillis).toInt())
                },
                modifier = Modifier.weight(1f).height(32.dp),
            )
            Text(
                // DESIGN.md §3: "duration shown, becoming a countdown while playing" — the
                // remaining time once this bubble is the one actually playing, the full length
                // otherwise (including before it has ever been played at all).
                formatDuration(if (isThis && controller.isPlaying) (durationMillis - positionMillis).toLong() else durationMillis.toLong()),
                style = BrainType.mono.copy(fontSize = 10.sp), color = fg.copy(alpha = 0.6f),
            )
        }
        Text(
            stringResource(R.string.transcribe_chip),
            style = BrainType.meta, color = fg.copy(alpha = 0.6f),
            modifier = Modifier.padding(top = 4.dp, start = 46.dp).clickable(onClick = onTranscribeUnavailable),
        )
    }
}

/** Phone default (DESIGN.md §3) — `internal`, not `private`: [ConversationScreen] reads it
 * directly for its own width-class-aware `voiceBubbleWidth` default (DESIGN.md §4, restyle
 * stage 5). */
internal val VOICE_BUBBLE_WIDTH = 250.dp

/** 28 amplitude bars (DESIGN.md §3) — [waveform] is `null` while [AudioBubble] is still decoding
 * (or could not decode at all: [WaveformExtractor] returning `null` on genuine failure), in which
 * case every bar renders at a flat 35%-height placeholder instead of a fabricated shape; a real
 * [waveform] draws each bar at its own decoded height. Either way, a bar at index `i / 28` of
 * [playedFraction] through the array is drawn at full [fg] opacity, the rest at 35% (DESIGN.md:
 * "played bars 100%, unplayed bars 35%"). Tap/drag anywhere on the row seeks — this REPLACES the
 * old `Slider` (DESIGN.md's own bar IS the scrub control, there is no separate one). */
@Composable
private fun WaveformBars(waveform: FloatArray?, playedFraction: Float, fg: Color, onSeek: (Float) -> Unit, modifier: Modifier = Modifier) {
    val barCount = WaveformExtractor.BAR_COUNT
    val heights = waveform ?: FloatArray(barCount) { 0.35f }
    val playedBars = (playedFraction * barCount).toInt()
    Canvas(
        // Tap-or-drag anywhere on the row seeks to that fraction (DESIGN.md's own bar IS the
        // scrub control — this REPLACES the old `Slider`). `awaitFirstDown` + `drag` (not
        // `detectTapGestures`/`detectDragGestures` separately) is the standard single-gesture
        // pattern for exactly this "tap OR drag, same handler either way" shape.
        modifier.fillMaxWidth().pointerInput(Unit) {
            awaitEachGesture {
                val down = awaitFirstDown()
                onSeek((down.position.x / size.width).coerceIn(0f, 1f))
                drag(down.id) { change ->
                    onSeek((change.position.x / size.width).coerceIn(0f, 1f))
                    change.consume()
                }
            }
        },
    ) {
        val barWidth = size.width / (barCount * 2 - 1)
        for (i in 0 until barCount) {
            val h = (heights.getOrElse(i) { 0.35f }).coerceIn(0.05f, 1f) * size.height
            val alpha = if (i < playedBars) 1f else 0.35f
            drawRoundRect(
                color = fg.copy(alpha = alpha),
                topLeft = Offset(x = i * barWidth * 2, y = (size.height - h) / 2),
                size = Size(barWidth, h),
                cornerRadius = CornerRadius(barWidth / 2, barWidth / 2),
            )
        }
    }
}

/** A sent location (P1 point 6): a small static row with the coordinates, no embedded map (the
 * whole app already avoids Google Maps/osmdroid-heavy widgets inside a chat bubble on purpose —
 * same "niente GMS" posture as the rest of this app family). The real deep-link is in
 * [ChatMessage.body] (a `https://maps.google.com/?q=...` link, same shape a real incoming
 * WhatsApp location uses — see `locationMessageContent`'s doc), which any Matrix client,
 * including this one's plain-text rendering fallback, can already open. */
@Composable
fun LocationBubble(msg: ChatMessage, fg: Color) {
    Row(
        Modifier.width(MEDIA_BUBBLE_WIDTH), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Icon(Icons.Rounded.LocationOn, contentDescription = null, tint = fg)
        Text(msg.geoUri?.removePrefix("geo:") ?: stringResource(R.string.media_location), style = BrainType.body, color = fg)
    }
}

/** File/generic attachment bubble (restyle stage 3, Part B point 2): filename, a document-type
 * icon ([fileKindFor]), a human-readable size, and a tap-to-download-then-open action. Does NOT
 * download eagerly on composition the way [AudioBubble] does — [AudioBubble]'s voice notes are
 * small and the whole point of that bubble is inline playback; a generic attachment can be a
 * 50 MB PDF, and downloading one just because Enrico scrolled past it would be exactly the kind
 * of surprise data use this app otherwise avoids (see [MediaFileCache]'s own doc on why media
 * download is already opt-in everywhere else: tapping to open a video/image is the opt-in there
 * too, this just makes it explicit for a case where the file is also often much bigger). */
@Composable
fun FileBubble(msg: ChatMessage, mediaFiles: MediaFileCache, fg: Color, onOpen: (file: File, filename: String, mimeType: String?) -> Unit, onFailed: () -> Unit) {
    val mxcUrl = msg.mediaUrl
    if (mxcUrl == null) {
        Text(mediaPreviewText(msg), style = BrainType.body, color = fg)
        return
    }
    var downloading by remember(mxcUrl) { mutableStateOf(false) }
    val filename = msg.body.ifBlank { stringResource(R.string.media_file) }
    val kind = fileKindFor(msg.mediaMimeType, filename)
    Row(
        Modifier.width(MEDIA_BUBBLE_WIDTH)
            .clickable(enabled = !downloading) {
                downloading = true
            }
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
            Text(humanReadableFileSize(msg.mediaSizeBytes), style = BrainType.meta, color = fg.copy(alpha = 0.6f))
        }
    }
    LaunchedEffect(downloading) {
        if (!downloading) return@LaunchedEffect
        val file = mediaFiles.fileFor(mxcUrl)
        downloading = false
        if (file != null) onOpen(file, filename, msg.mediaMimeType) else onFailed()
    }
}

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

private fun formatDuration(millis: Long): String {
    val totalSeconds = TimeUnit.MILLISECONDS.toSeconds(millis.coerceAtLeast(0))
    val minutes = totalSeconds / 60
    val seconds = totalSeconds % 60
    return "%d:%02d".format(minutes, seconds)
}
