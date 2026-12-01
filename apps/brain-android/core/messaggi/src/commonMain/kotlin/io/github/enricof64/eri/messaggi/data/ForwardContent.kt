// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import kotlinx.serialization.json.JsonObject

/** `geo:45.1,7.6;u=20` -> ("45.1", "7.6"), or null when it is not two numbers. Keeps the original text. */
internal fun geoUriParts(geoUri: String): Pair<String, String>? {
    val body = geoUri.removePrefix("geo:").substringBefore(';')
    val parts = body.split(',')
    if (parts.size < 2) return null
    val lat = parts[0].trim()
    val lon = parts[1].trim()
    if (lat.toDoubleOrNull() == null || lon.toDoubleOrNull() == null) return null
    return lat to lon
}

/**
 * The `m.room.message` content that sends [msg]'s attachment again, with NO re-upload: the same `mxc://`
 * url plus the info the bridges need (mimetype, size, w/h, duration, the voice marker). A location is
 * rebuilt from its coordinates. `null` when [msg] has nothing to forward. The message shows as a normal
 * one: no «forwarded» marker is added.
 */
fun forwardedMediaContent(msg: ChatMessage): JsonObject? = when (msg.msgtype) {
    "m.location" -> msg.geoUri?.let(::geoUriParts)?.let { (lat, lon) -> locationMessageContent(lat, lon) }
    "m.image", "m.video", "m.audio", "m.file" -> msg.mediaUrl?.takeIf { it.isNotBlank() }?.let { url ->
        mediaMessageContent(
            msgtype = msg.msgtype, mxcUrl = url,
            filename = msg.mediaFilename?.takeIf { it.isNotBlank() } ?: msg.body.ifBlank { "file" },
            mimeType = msg.mediaMimeType?.takeIf { it.isNotBlank() } ?: defaultMime(msg.msgtype),
            sizeBytes = msg.mediaSizeBytes ?: 0L,
            widthPx = msg.mediaWidth, heightPx = msg.mediaHeight, durationMillis = msg.mediaDurationMillis,
            isVoice = msg.mediaIsVoice, caption = msg.caption, isGif = msg.mediaIsGif,
        )
    }
    else -> null
}

private fun defaultMime(msgtype: String) = when (msgtype) {
    "m.image" -> "image/jpeg"
    "m.video" -> "video/mp4"
    "m.audio" -> "audio/ogg"
    else -> "application/octet-stream"
}
