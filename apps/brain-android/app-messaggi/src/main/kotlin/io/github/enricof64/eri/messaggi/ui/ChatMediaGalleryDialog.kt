// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.content.Intent
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.BrokenImage
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.net.toUri
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.FileOpening
import io.github.enricof64.eri.messaggi.data.FullImageLoader
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.PdfThumbnailLoader
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.fileDisplayName
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/**
 * Feature request ("quando clicco sul nome dovrebbe darmi tipo tutti i media che sono stati
 * condivisi in quella chat, tutti i link, tutti i documenti PDF, un po' come il caso oggi
 * esattamente con WhatsApp"): WhatsApp's own per-chat "Media, link e documenti" screen.
 *
 * Deliberately a [Dialog] opened from WITHIN [ConversationScreen] (same mechanism as
 * [ImageViewerDialog]/[VideoPlayerDialog] right next to its own call site), not a new
 * [io.github.enricof64.eri.messaggi.ui.MessaggiApp] `OverlayRoute`: an `OverlayRoute` replaces
 * the whole conversation pane while shown (see `MessaggiApp.kt`'s own `when` blocks), which would
 * throw away [ConversationScreen]'s `rememberSaveable` draft/scroll state. Staying self-contained
 * inside this file also sidesteps a merge conflict with the "Partecipanti" group screen (landed
 * in parallel — `ParticipantsScreen.kt`, wired through `onTitleClick`, heavily editing
 * `MessaggiApp.kt`), which this round deliberately leaves untouched.
 *
 * Not folded into `ParticipantsScreen` either, even though that is now a real screen reachable
 * from this one: it is GROUP-chats-only, while this feature request explicitly asked for "sia
 * 1:1 che gruppi". A single entry point that works identically for both room kinds is simpler
 * than teaching `ParticipantsScreen` a tab structure it does not have AND still needing a second
 * path for 1:1s — i.e. this would not actually avoid a parallel entry point, just split it across
 * two files instead of one. Reachable two ways since "Info chat" ([InfoChatScreen]) shipped: this
 * dialog's own header icon on [ConversationScreen] (unchanged, the original entry point) and
 * "Info chat"'s own "Media, link e documenti" row — both render this SAME composable, never a
 * second copy.
 *
 * Scope, honestly: [messages] is exactly whatever [ChatMessage]s [ConversationScreen] already has
 * loaded for this room — no new server/search call. See [sharedMediaMessages]'s own top-of-file
 * doc for the full "loaded messages only" limitation; it is intentional for this round, not an
 * oversight (a full room-history server-side search is a separate, bigger feature).
 */
@Composable
fun ChatMediaGalleryDialog(
    roomTitle: String,
    messages: List<ChatMessage>,
    imageThumbnails: ImageThumbnailLoader,
    fullImages: FullImageLoader,
    mediaFiles: MediaFileCache,
    pdfThumbnails: PdfThumbnailLoader,
    onDismiss: () -> Unit,
) {
    val c = BrainTheme.colors
    val context = LocalContext.current
    var tab by rememberSaveable { mutableStateOf(GalleryTab.MEDIA) }
    // Same local-dialog pattern [ConversationScreen] itself uses for [viewerMxcUrl]/[playerMxcUrl]
    // — tapping a grid cell here opens the SAME full-screen viewers the bubbles already use,
    // never a second, divergent image/video viewer.
    var viewerMxcUrl by remember { mutableStateOf<String?>(null) }
    var playerMxcUrl by remember { mutableStateOf<String?>(null) }
    // Surfaced INSIDE this dialog, not through [ConversationScreen]'s own `mediaError` line —
    // that line renders behind this full-screen Dialog and would be invisible while it's open.
    var error by remember { mutableStateOf<String?>(null) }

    val mediaMessages = remember(messages) { sharedMediaMessages(messages) }
    val documentMessages = remember(messages) { sharedDocumentMessages(messages) }
    val links = remember(messages) { extractSharedLinks(messages) }
    // Seeded from THIS screen's own [mediaMessages] (its grid order), not [ConversationScreen]'s —
    // see this file's own top-of-file doc on why this dialog can show images further back than
    // what the conversation view currently has loaded, and [imageViewerItems]'s own doc on why
    // that order is kept as-is rather than re-sorted again here.
    val viewerImages = remember(mediaMessages) { imageViewerItems(mediaMessages) }

    val openLinkFailedMessage = stringResource(Res.string.media_gallery_open_link_failed)
    val fileOpenFailedMessage = stringResource(Res.string.file_open_failed)

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(c.bg)) {
            Row(
                Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 8.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onDismiss) {
                    Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.close_cd), tint = c.t1)
                }
                Column(Modifier.weight(1f).padding(start = 4.dp)) {
                    Text(
                        stringResource(Res.string.media_gallery_title), style = BrainType.cardTitle, color = c.t1,
                        maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                    Text(roomTitle, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            TabRow(selectedTabIndex = tab.ordinal, containerColor = c.bg, contentColor = c.t1, divider = {}) {
                Tab(
                    selected = tab == GalleryTab.MEDIA, onClick = { tab = GalleryTab.MEDIA },
                    text = { Text(stringResource(Res.string.media_gallery_tab_media), style = BrainType.label) },
                )
                Tab(
                    selected = tab == GalleryTab.LINKS, onClick = { tab = GalleryTab.LINKS },
                    text = { Text(stringResource(Res.string.media_gallery_tab_links), style = BrainType.label) },
                )
                Tab(
                    selected = tab == GalleryTab.DOCUMENTS, onClick = { tab = GalleryTab.DOCUMENTS },
                    text = { Text(stringResource(Res.string.media_gallery_tab_documents), style = BrainType.label) },
                )
            }
            val currentError = error
            if (currentError != null) {
                Text(
                    currentError, color = c.rose, style = BrainType.meta,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
                )
            }
            Box(Modifier.weight(1f).fillMaxWidth()) {
                when (tab) {
                    GalleryTab.MEDIA -> MediaGrid(
                        mediaMessages, imageThumbnails,
                        onOpenImage = { viewerMxcUrl = it }, onOpenVideo = { playerMxcUrl = it },
                    )
                    GalleryTab.LINKS -> LinkList(
                        links,
                        onOpenLink = { url ->
                            val intent = Intent(Intent.ACTION_VIEW, url.toUri())
                            runCatching { context.startActivity(intent) }.onFailure { error = openLinkFailedMessage }
                        },
                    )
                    GalleryTab.DOCUMENTS -> DocumentList(
                        documentMessages, mediaFiles, pdfThumbnails,
                        onOpen = { file, filename, mimeType ->
                            val intent = FileOpening.openFileIntent(context, file, filename, mimeType)
                            if (intent == null) {
                                error = fileOpenFailedMessage
                            } else {
                                runCatching { context.startActivity(intent) }.onFailure { error = fileOpenFailedMessage }
                            }
                        },
                        onOpenFailed = { error = fileOpenFailedMessage },
                    )
                }
            }
        }
    }
    // Rendered OUTSIDE the Dialog's own Column above (same as [ConversationScreen]'s own
    // `viewerMxcUrl?.let { ... }` right after its root `Column`) — a nested `Dialog` composed
    // from inside another `Dialog`'s content works fine on Android (each gets its own Window),
    // this placement just mirrors the existing convention rather than inventing a new one.
    viewerMxcUrl?.let { url ->
        ImageViewerDialog(
            images = viewerImages, initialIndex = initialPageIndexFor(viewerImages, url),
            loader = fullImages, mediaFiles = mediaFiles, onDismiss = { viewerMxcUrl = null },
        )
    }
    playerMxcUrl?.let { url -> VideoPlayerDialog(url, mediaFiles, onDismiss = { playerMxcUrl = null }) }
}

private enum class GalleryTab { MEDIA, LINKS, DOCUMENTS }

/** Square thumbnail grid (SPEC: "un po' come il caso... con WhatsApp" — WhatsApp's own Media tab
 * is a dense grid, not a bubble-shaped list). [GridCells.Fixed] + [LazyVerticalGrid] so only the
 * cells actually on screen ever call [ImageThumbnailLoader.load] — the same "only what's visible
 * fetches" discipline [ChatListScreen]'s own avatar rows already follow. */
@Composable
private fun MediaGrid(messages: List<ChatMessage>, thumbnails: ImageThumbnailLoader, onOpenImage: (String) -> Unit, onOpenVideo: (String) -> Unit) {
    val c = BrainTheme.colors
    if (messages.isEmpty()) {
        EmptySection(stringResource(Res.string.media_gallery_empty_media))
        return
    }
    LazyVerticalGrid(
        columns = GridCells.Fixed(3),
        contentPadding = PaddingValues(4.dp),
        modifier = Modifier.fillMaxSize(),
    ) {
        items(messages, key = { it.eventId }) { msg ->
            val mxcUrl = msg.mediaUrl ?: return@items
            Box(
                Modifier.padding(2.dp).aspectRatio(1f).clip(RoundedCornerShape(6.dp)).background(c.s3)
                    .clickable { if (msg.msgtype == "m.video") onOpenVideo(mxcUrl) else onOpenImage(mxcUrl) },
                contentAlignment = Alignment.Center,
            ) {
                if (msg.msgtype == "m.video") {
                    // No per-video thumbnail exists on this bridge pair (see [VideoBubble]'s own
                    // doc: neither bridge advertises `info.thumbnail_url`) — same static
                    // play-icon placeholder tile that bubble already shows, just square here.
                    Icon(Icons.Rounded.Videocam, contentDescription = stringResource(Res.string.media_video), tint = c.t2, modifier = Modifier.size(28.dp))
                } else {
                    MediaGridImageThumbnail(mxcUrl, thumbnails)
                }
            }
        }
    }
}

@Composable
private fun MediaGridImageThumbnail(mxcUrl: String, thumbnails: ImageThumbnailLoader) {
    val c = BrainTheme.colors
    var bitmap by remember(mxcUrl) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(mxcUrl) { mutableStateOf(false) }
    LaunchedEffect(mxcUrl) {
        bitmap = null
        failed = false
        val bytes = thumbnails.load(mxcUrl)
        bitmap = bytes?.let { runCatching { BitmapFactory.decodeByteArray(it, 0, it.size)?.asImageBitmap() }.getOrNull() }
        if (bitmap == null) failed = true
    }
    when {
        bitmap != null -> Image(bitmap!!, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
        failed -> Icon(Icons.Rounded.BrokenImage, contentDescription = null, tint = c.t2, modifier = Modifier.size(24.dp))
        else -> CircularProgressIndicator(color = c.aqua, modifier = Modifier.size(20.dp))
    }
}

/** One row per URL (SPEC: "un elenco di URL con il testo del messaggio/mittente come contesto" —
 * see this file's own [ChatMediaGalleryDialog] doc): the bare link alone, without the surrounding
 * message, would read as far less useful than WhatsApp's own Link tab. */
@Composable
private fun LinkList(links: List<SharedLink>, onOpenLink: (String) -> Unit) {
    val c = BrainTheme.colors
    if (links.isEmpty()) {
        EmptySection(stringResource(Res.string.media_gallery_empty_links))
        return
    }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp)) {
        items(links, key = { it.eventId }) { link ->
            Column(
                Modifier.fillMaxWidth().clickable { onOpenLink(link.url) }.padding(vertical = 10.dp),
            ) {
                Text(link.url, style = BrainType.bodySmall, color = c.aqua, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(link.messageBody, style = BrainType.meta, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
                Text(
                    "${link.senderName} · ${formatGalleryTimestamp(link.timestampMillis)}", style = BrainType.meta, color = c.t3,
                    modifier = Modifier.padding(top = 2.dp),
                )
            }
        }
    }
}

/** One row per shared PDF, reusing [FileOpening.openFileIntent] — the EXACT mechanism
 * [ConversationScreen]'s own `onOpenFile` callback already uses for [FileBubble] — rather than a
 * second way to open a file. Deliberately does NOT reuse [FileBubble] itself/[PdfThumbnailLoader]
 * for a preview thumbnail here: that composable is 240dp-bubble-shaped and would need a PDF
 * rendered just to show a list row, which [FileBubble]'s own doc already explains is NOT eager
 * (needs a full download first) — exactly the silent-bulk-download this list must avoid too,
 * doubly so since every row would try at once rather than one bubble scrolling into view. */
@Composable
private fun DocumentList(
    messages: List<ChatMessage>,
    mediaFiles: MediaFileCache,
    pdfThumbnails: PdfThumbnailLoader,
    onOpen: (file: java.io.File, filename: String, mimeType: String?) -> Unit,
    onOpenFailed: () -> Unit,
) {
    if (messages.isEmpty()) {
        EmptySection(stringResource(Res.string.media_gallery_empty_documents))
        return
    }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp)) {
        items(messages, key = { it.eventId }) { msg -> DocumentRow(msg, mediaFiles, onOpen, onOpenFailed) }
    }
}

@Composable
private fun DocumentRow(
    msg: ChatMessage,
    mediaFiles: MediaFileCache,
    onOpen: (file: java.io.File, filename: String, mimeType: String?) -> Unit,
    onOpenFailed: () -> Unit,
) {
    val c = BrainTheme.colors
    val mxcUrl = msg.mediaUrl ?: return
    val filename = msg.fileDisplayName ?: stringResource(Res.string.media_file)
    var downloading by remember(mxcUrl) { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().clickable(enabled = !downloading) { downloading = true }.padding(vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(Modifier.size(38.dp).clip(CircleShape).background(c.t1.copy(alpha = 0.08f)), contentAlignment = Alignment.Center) {
            if (downloading) {
                CircularProgressIndicator(color = c.aqua, modifier = Modifier.size(18.dp))
            } else {
                Icon(Icons.Rounded.PictureAsPdf, contentDescription = null, tint = c.t1, modifier = Modifier.size(20.dp))
            }
        }
        Column(Modifier.weight(1f)) {
            Text(filename, style = BrainType.bodySmall, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                humanReadableFileSize(msg.mediaSizeBytes).ifBlank { formatGalleryTimestamp(msg.timestampMillis) },
                style = BrainType.meta, color = c.t3,
            )
        }
    }
    LaunchedEffect(downloading) {
        if (!downloading) return@LaunchedEffect
        val file = mediaFiles.fileFor(mxcUrl)
        downloading = false
        if (file != null) onOpen(file, filename, msg.mediaMimeType) else onOpenFailed()
    }
}

@Composable
private fun EmptySection(message: String) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Text(message, color = c.t3, style = BrainType.body)
    }
}

private val galleryTimestampFormatter = DateTimeFormatter.ofPattern("d MMM yyyy, HH:mm")

private fun formatGalleryTimestamp(millis: Long): String =
    galleryTimestampFormatter.format(Instant.ofEpochMilli(millis).atZone(ZoneId.systemDefault()))
