// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.data.FullImageLoader
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.PdfThumbnailLoader
import io.github.enricof64.eri.messaggi.data.StaticMapLoader
import io.github.enricof64.eri.messaggi.data.WaveformExtractor
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.ui.theme.BrainTheme
import java.io.File
import io.github.enricof64.eri.messaggi.resources.*

// ── Previews ─────────────────────────────────────────────────────────────────────────────────
// No Compose screenshot-test harness in this repo (see the module README): a Preview that
// compiles cleanly stands in for one. Names/numbers below are fictional placeholders, never real
// data (see the repo's privacy rules) — same convention as ChatListScreen's own previews.

/** The 4th/5th preview loaders ([PdfThumbnailLoader]/[StaticMapLoader]) have no `api`/`session` of
 * their own (see their own docs: neither ever talks to the Matrix homeserver) — a plain data
 * class rather than extending [Triple] to a non-existent `Quintuple`. */
private data class PreviewLoaders(
    val thumbnails: ImageThumbnailLoader, val fullImages: FullImageLoader, val mediaFiles: MediaFileCache, val pdfThumbnails: PdfThumbnailLoader,
    val staticMaps: StaticMapLoader,
)

@Composable
private fun previewLoaders(): PreviewLoaders {
    val api = io.github.enricof64.eri.messaggi.data.MatrixApi(io.ktor.client.HttpClient())
    val session = io.github.enricof64.eri.messaggi.data.MatrixSession(
        io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage(), io.github.enricof64.eri.shared.profile.InMemorySecretStorage(),
    )
    val cacheDir = LocalContext.current.cacheDir
    return remember {
        PreviewLoaders(
            ImageThumbnailLoader(api, session), FullImageLoader(api, session), MediaFileCache(api, session, cacheDir), PdfThumbnailLoader(),
            StaticMapLoader(),
        )
    }
}

@Composable
private fun previewAvatarLoader(): AvatarLoader {
    val api = io.github.enricof64.eri.messaggi.data.MatrixApi(io.ktor.client.HttpClient())
    val session = io.github.enricof64.eri.messaggi.data.MatrixSession(
        io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage(), io.github.enricof64.eri.shared.profile.InMemorySecretStorage(),
    )
    return remember { AvatarLoader(api, session) }
}

private fun previewMessage(
    eventId: String, sender: String, senderName: String, body: String, mine: Boolean,
    minutesAgo: Long, msgtype: String = "m.text", mediaSizeBytes: Long? = null, mediaMimeType: String? = null,
    caption: String? = null,
) = ChatMessage(
    eventId = eventId, roomId = "!preview:example.org", sender = sender, senderName = senderName, body = body,
    timestampMillis = System.currentTimeMillis() - minutesAgo * 60_000, mine = mine, msgtype = msgtype,
    mediaSizeBytes = mediaSizeBytes, mediaMimeType = mediaMimeType, caption = caption,
)

/** A 1:1 chat (DESIGN.md §3's own bug report): text + image + voice note + file bubbles, both
 * sides — confirms [isGroupConversation] keeps the sender name HIDDEN here even though the
 * preview deliberately includes a third "own ghost"-shaped sender (see that function's own doc),
 * and that a sent `t1` bubble's text/time/file-size stay legible ([MessageBubble]'s `fg`). */
private val previewOneOnOneMessages = listOf(
    previewMessage("\$1", "@alice:example.org", "Alice", "Ci vediamo stasera per cena?", mine = false, minutesAgo = 40),
    previewMessage("\$2", "@alex:example.org", "Alex", "Sì, verso le 20!", mine = true, minutesAgo = 38),
    previewMessage("\$3", "@alex-ghost-1:example.org", "Alex", "Porto anche il dolce", mine = true, minutesAgo = 37),
    previewMessage("\$4", "@alice:example.org", "Alice", "Perfetto 🎉", mine = false, minutesAgo = 20, msgtype = "m.image"),
    previewMessage("\$4b", "@alice:example.org", "Alice", "Ordine confermato\nIl tuo ordine è stato registrato.", mine = false, minutesAgo = 18, msgtype = "m.image", caption = "Ordine confermato\nIl tuo ordine è stato registrato."),
    previewMessage("\$5", "@alex:example.org", "Alex", "Voice message.ogg", mine = true, minutesAgo = 15, msgtype = "m.audio"),
    previewMessage("\$6", "@alice:example.org", "Alice", "contratto.pdf", mine = false, minutesAgo = 5, msgtype = "m.file", mediaSizeBytes = 204_800L, mediaMimeType = "application/pdf"),
)

/** A real group chat — the SAME [isGroupConversation] check, proving the fix is specific to a
 * true 1:1 and not a blanket "never show names" regression: two distinct non-mine senders here
 * means the sender name (colour-coded, see [senderColor]) is shown above every received bubble. */
private val previewGroupMessages = listOf(
    previewMessage("\$g1", "@alice:example.org", "Alice", "Qualcuno porta le bevande?", mine = false, minutesAgo = 30),
    previewMessage("\$g2", "@bob:example.org", "Bob", "Ci penso io!", mine = false, minutesAgo = 28),
    previewMessage("\$g2b", "@bob:example.org", "Bob", "Porto anche il ghiaccio", mine = false, minutesAgo = 27),
    previewMessage("\$g2c", "@bob:example.org", "Bob", "E i bicchieri", mine = false, minutesAgo = 26),
    previewMessage("\$g3", "@alex:example.org", "Alex", "Grazie Bob 🙏", mine = true, minutesAgo = 22),
    previewMessage("\$g4", "@alex:example.org", "Alex", "Alle 20 da me", mine = true, minutesAgo = 21),
)

@Composable
private fun ConversationScreenPreviewContent(
    messages: List<ChatMessage>,
    title: String,
    /** Bug fix (FIX 5): a non-null value here previews [StagedAttachmentPreview] above the
     * composer, exactly as it renders once a real camera/gallery pick is staged. */
    stagedAttachment: StagedAttachment? = null,
    /** Feature request, Part B: a non-null value here previews [VoiceNoteReviewRow] in place of
     * the ordinary composer, exactly as it renders once recording has been stopped. */
    stagedVoiceNote: StagedVoiceNote? = null,
) {
    val (thumbnails, fullImages, mediaFiles, pdfThumbnails, staticMaps) = previewLoaders()
    val previewScope = rememberCoroutineScope()
    val previewContext = LocalContext.current
    val audioController = remember { AudioPlaybackController(previewScope, previewContext.applicationContext) }
    ConversationScreen(
        title = title,
        messages = messages,
        sending = false,
        error = null,
        myUserId = "@alex:example.org",
        editable = true,
        locationSupported = true,
        fileSupported = true,
        uploadingMedia = false,
        onBack = {},
        onSend = { _, _ -> },
        onLoadOlder = {},
        onEdit = { _, _ -> },
        onSendLocation = { _, _ -> },
        onSendFile = {},
        stagedAttachment = stagedAttachment,
        stagedVoiceNote = stagedVoiceNote,
        maxUploadSizeBytes = { 50L * 1024 * 1024 },
        imageThumbnails = thumbnails,
        fullImages = fullImages,
        mediaFiles = mediaFiles,
        pdfThumbnails = pdfThumbnails,
        staticMaps = staticMaps,
        onTitleClick = {},
        avatars = previewAvatarLoader(),
        headerSubtitle = "WA FR · +33 6 39 98 xx xx",
        roomChannelLabel = "WA FR",
        nativeSmsChannel = null,
        initialUnreadCount = 2,
        audioController = audioController,
    )
}

@Preview(name = "Chat 1:1 — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 900)
@Composable
private fun ConversationScreenOneOnOneDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice") }
}

@Preview(name = "Chat 1:1 — light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 900)
@Composable
private fun ConversationScreenOneOnOneLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice") }
}

// Bug fix (FIX 5, real-device report: "when I take a picture... it sends immediately...
// instead it should go back to the message"): the staged-attachment preview row above the composer.

private val previewStagedPhoto = StagedAttachment(PickedMedia(bytes = ByteArray(0), filename = "foto.jpg", mimeType = "image/jpeg"), isVideo = false)

@Preview(name = "Chat 1:1 — foto in attesa, dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 900)
@Composable
private fun ConversationScreenStagedAttachmentDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice", stagedAttachment = previewStagedPhoto) }
}

@Preview(name = "Chat 1:1 — foto in attesa, light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 900)
@Composable
private fun ConversationScreenStagedAttachmentLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice", stagedAttachment = previewStagedPhoto) }
}

// Feature request, Part B: the voice-note review row in place of the composer — the file does
// not need to exist on disk for the preview (no real decode happens inside the Compose preview
// renderer either way; [WaveformExtractor.extract]'s own `runCatching` just falls back to the
// flat placeholder bar, same as a genuinely undecodable file on a real device would).

private val previewStagedVoiceNote = StagedVoiceNote(File("/preview/voice-note.ogg"), durationMillis = 7_000L)

@Preview(name = "Chat 1:1 — vocale in revisione, dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 900)
@Composable
private fun ConversationScreenStagedVoiceNoteDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice", stagedVoiceNote = previewStagedVoiceNote) }
}

@Preview(name = "Chat 1:1 — vocale in revisione, light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 900)
@Composable
private fun ConversationScreenStagedVoiceNoteLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice", stagedVoiceNote = previewStagedVoiceNote) }
}

@Preview(name = "Chat gruppo — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 700)
@Composable
private fun ConversationScreenGroupDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { ConversationScreenPreviewContent(previewGroupMessages, "Cena di sabato") }
}

@Preview(name = "Chat gruppo — light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 700)
@Composable
private fun ConversationScreenGroupLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { ConversationScreenPreviewContent(previewGroupMessages, "Cena di sabato") }
}

// ── Fold (DESIGN.md §4, restyle stage 5) three-pane preview: rail + list pane + chat pane, both
// themes — [FoldRail]/[ChatListScreen] are plain composables (no `MessaggiContainer` needed), so
// this renders them directly rather than going through [io.github.enricof64.eri.messaggi.ui.MessaggiApp]'s
// own `WideLayout` (which needs a real app/view-model). Fictional data only, same already-vetted
// placeholder strings this module's other previews already use (never a fresh name/number) —
// "Alice"/"Bob"/"Team Cantina"/"Carla" from [ChatListScreen]'s own previews, "+33 6 39 98 xx xx"/
// "+39 345 xx xx xxx" from [ComposerScreen]'s own previews. ──

private val foldPreviewCategories = listOf(
    ChatCategory("wa-fr", "+33 6 39 98 xx xx", RoomSource.WHATSAPP),
    ChatCategory("wa-it", "+39 345 xx xx xxx", RoomSource.WHATSAPP),
    ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS),
)

private fun foldPreviewRoom(
    id: String, name: String, source: RoomSource, category: ChatCategory, body: String,
    unread: Int = 0, pinned: Boolean = false, minutesAgo: Long = 5,
) = ChatRoom(
    roomId = id, displayName = name, source = source,
    lastMessage = ChatMessage(
        eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = name, body = body,
        timestampMillis = System.currentTimeMillis() - minutesAgo * 60_000, mine = false, msgtype = "m.text",
    ),
    unreadCount = unread, categories = setOf(category), pinned = pinned,
)

private val foldPreviewRooms = listOf(
    foldPreviewRoom("!1", "Alice", RoomSource.WHATSAPP, foldPreviewCategories[0], "Ci vediamo stasera?", unread = 2, pinned = true, minutesAgo = 4),
    foldPreviewRoom("!2", "Bob", RoomSource.WHATSAPP, foldPreviewCategories[0], "Il codice è 48213, grazie!", unread = 1, minutesAgo = 20),
    foldPreviewRoom("!3", "Team Cantina", RoomSource.SMS_RCS, foldPreviewCategories[2], "Vocale ricevuto", minutesAgo = 60),
    foldPreviewRoom("!4", "Carla", RoomSource.WHATSAPP, foldPreviewCategories[0], "Foto inviata", minutesAgo = 180),
)

@Composable
private fun FoldThreePaneContent() {
    val c = BrainTheme.colors
    val (thumbnails, fullImages, mediaFiles, pdfThumbnails, staticMaps) = previewLoaders()
    val previewScope = rememberCoroutineScope()
    val previewContext = LocalContext.current
    val audioController = remember { AudioPlaybackController(previewScope, previewContext.applicationContext) }
    Row(Modifier.fillMaxSize().background(c.bg)) {
        FoldRail(
            categories = foldPreviewCategories, rooms = foldPreviewRooms, selected = null, onSelect = {},
            modifier = Modifier.width(84.dp).fillMaxHeight(),
        )
        Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        ChatListScreen(
            rooms = foldPreviewRooms, categories = foldPreviewCategories, selectedCategory = null, onSelectCategory = {},
            syncError = null, hasSyncedOnce = true, showCategoryChips = false, onOpen = {}, onSignOut = {}, onNewChat = {},
            avatars = previewAvatarLoader(), onTogglePin = {}, isFoldWidth = true, selectedRoomId = "!1",
            modifier = Modifier.width(400.dp).fillMaxHeight(),
        )
        Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        Box(Modifier.weight(1f).fillMaxHeight()) {
            ConversationScreen(
                title = "Alice", messages = previewOneOnOneMessages, sending = false, error = null,
                myUserId = "@alex:example.org", editable = true, locationSupported = true, fileSupported = true,
                uploadingMedia = false, onBack = {}, onSend = { _, _ -> }, onLoadOlder = {}, onEdit = { _, _ -> },
                onSendLocation = { _, _ -> }, onSendFile = {},
                maxUploadSizeBytes = { 50L * 1024 * 1024 }, imageThumbnails = thumbnails, fullImages = fullImages, mediaFiles = mediaFiles,
                pdfThumbnails = pdfThumbnails, staticMaps = staticMaps,
                onTitleClick = {}, avatars = previewAvatarLoader(), headerSubtitle = "WA FR · +33 6 39 98 xx xx",
                roomChannelLabel = "WA FR", nativeSmsChannel = null, initialUnreadCount = 2, isFoldWidth = true,
                audioController = audioController,
            )
        }
    }
}

@Preview(name = "Fold (3 pannelli) — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 900, heightDp = 700)
@Composable
private fun FoldThreePaneDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { FoldThreePaneContent() }
}

@Preview(name = "Fold (3 pannelli) — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 900, heightDp = 700)
@Composable
private fun FoldThreePaneLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { FoldThreePaneContent() }
}
