package io.github.enricof64.eri.messaggi.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Slider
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
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.MediaFileCache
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
 * [ChatMessage.mediaUrl] at all, or the thumbnail fetch fails. */
@Composable
fun ImageBubble(msg: ChatMessage, thumbnails: ImageThumbnailLoader, onOpen: (mxcUrl: String) -> Unit) {
    val mxcUrl = msg.mediaUrl
    if (mxcUrl == null) {
        Text(mediaPreviewText(msg), style = BrainType.body)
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
        Modifier.width(MEDIA_BUBBLE_WIDTH).aspectRatio(aspect).clip(RoundedCornerShape(12.dp)).background(c.s3)
            .clickable(enabled = !failed) { onOpen(mxcUrl) },
        contentAlignment = Alignment.Center,
    ) {
        val current = bitmap
        when {
            current != null -> Image(current, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxWidth())
            failed -> Text(mediaPreviewText(msg), style = BrainType.meta, color = c.t3)
            else -> CircularProgressIndicator(color = c.aqua, modifier = Modifier.size(24.dp))
        }
    }
}

/** Video bubble (P1 point 3): a static placeholder with a play icon, never a real frame — Synapse
 * does not thumbnail video, and neither bridge's own `com.beeper.room_features` advertises a
 * `thumbnail_url` step for one either (verified live, 2026-11-09; also confirmed directly: a
 * real `m.video` event sampled from this homeserver carries no `info.thumbnail_url` at all).
 * Tapping opens [VideoPlayerDialog] full-screen — no inline playback/controls for this round (not
 * asked for: "va bene aprire un player a schermo intero semplice"). */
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
        Modifier.width(MEDIA_BUBBLE_WIDTH).aspectRatio(aspect).clip(RoundedCornerShape(12.dp)).background(c.s3)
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

/** Inline audio/voice-note player (P1 points 2/5): play/pause, a draggable progress bar, and the
 * duration. Downloads the file to [MediaFileCache] first (see that class's doc on why — this
 * homeserver does not support `Range`, so a local file is what makes dragging the bar actually
 * work) — the controls are disabled with a small spinner until that finishes. [controller] is
 * one shared player for the whole screen (see its own doc): starting this bubble stops whichever
 * other one was playing. */
@Composable
fun AudioBubble(msg: ChatMessage, mediaFiles: MediaFileCache, controller: AudioPlaybackController) {
    val mxcUrl = msg.mediaUrl
    if (mxcUrl == null) {
        Text(mediaPreviewText(msg), style = BrainType.body)
        return
    }
    val c = BrainTheme.colors
    var file by remember(mxcUrl) { mutableStateOf<File?>(null) }
    var failed by remember(mxcUrl) { mutableStateOf(false) }
    LaunchedEffect(mxcUrl) {
        file = mediaFiles.fileFor(mxcUrl)
        if (file == null) failed = true
    }
    val isThis = controller.playingEventId == msg.eventId
    val durationMillis = if (isThis && controller.durationMillis > 0) controller.durationMillis else (msg.mediaDurationMillis?.toInt() ?: 0)
    val positionMillis = if (isThis) controller.positionMillis else 0
    Row(
        Modifier.width(MEDIA_BUBBLE_WIDTH).padding(vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        IconButton(
            onClick = { file?.let { controller.toggle(msg.eventId, it) } },
            enabled = file != null,
        ) {
            when {
                file == null && !failed -> CircularProgressIndicator(color = c.aqua, modifier = Modifier.size(18.dp))
                isThis && controller.isPlaying -> Icon(Icons.Rounded.Pause, contentDescription = stringResource(R.string.audio_pause), tint = c.aqua)
                else -> Icon(Icons.Rounded.PlayArrow, contentDescription = stringResource(R.string.audio_play), tint = c.aqua)
            }
        }
        Column(Modifier.weight(1f)) {
            Slider(
                value = if (durationMillis > 0) positionMillis.toFloat() / durationMillis else 0f,
                onValueChange = { fraction ->
                    val target = (fraction * durationMillis).toInt()
                    if (isThis) controller.seekTo(target)
                },
                enabled = isThis && durationMillis > 0,
                modifier = Modifier.height(24.dp),
            )
            Text(formatDuration(durationMillis.toLong()), style = BrainType.meta, color = c.t3)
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
fun LocationBubble(msg: ChatMessage) {
    val c = BrainTheme.colors
    Row(
        Modifier.width(MEDIA_BUBBLE_WIDTH), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Icon(Icons.Rounded.LocationOn, contentDescription = null, tint = c.rose)
        Text(msg.geoUri?.removePrefix("geo:") ?: stringResource(R.string.media_location), style = BrainType.body, color = c.t1)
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
