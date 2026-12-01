// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/**
 * The built-in sticker pack: big emoji. Each is drawn on this phone into a transparent PNG (the device's own
 * emoji font) and sent as a picture, so the APK ships no image files and carries no third-party artwork or
 * licence. Order is the order in the picker.
 */
val STICKER_EMOJI: List<String> = listOf(
    "😀", "😂", "🥹", "😍", "🥰", "😘", "😎", "🤩", "🤔", "😴", "😭", "😡",
    "🥳", "🤗", "🙄", "😅", "😇", "🤯", "🫡", "🫶", "👍", "👎", "👏", "🙏",
    "💪", "👀", "🔥", "✨", "❤️", "💔", "🎉", "🎂", "🍕", "🍺", "☕", "🌹",
    "🐶", "🐱", "🦄", "🌈", "☀️", "🌙", "⭐", "💯", "✅", "❌", "🚀", "🏠",
)

/** What a GIF is sent as: a GIF/WebP picture as `m.image`, an MP4 as `m.video`. */
fun gifMessageType(mime: String): String = if (mime.startsWith("video/")) "m.video" else "m.image"

/** A file name for a picked GIF (`gif-<id>.gif` / `.mp4` / `.webp`); the id is reduced to safe characters. */
fun gifFileName(id: String, mime: String): String {
    val ext = when {
        mime.startsWith("video/") -> "mp4"
        mime == "image/webp" -> "webp"
        else -> "gif"
    }
    val safe = id.filter { it.isLetterOrDigit() || it == '-' || it == '_' }.take(40).ifEmpty { "x" }
    return "gif-$safe.$ext"
}

/** A sticker is a real `m.sticker` event only on WhatsApp chats; elsewhere (SMS/RCS) it is sent as a picture. */
fun stickerAsEvent(source: RoomSource): Boolean = source == RoomSource.WHATSAPP

/** Whether the GIF / sticker button is offered: the chat must be a Matrix chat (not a phone-only SMS one). */
fun gifStickerButtonVisible(attachmentsEnabled: Boolean, phoneOnlyRoom: Boolean): Boolean = attachmentsEnabled && !phoneOnlyRoom
