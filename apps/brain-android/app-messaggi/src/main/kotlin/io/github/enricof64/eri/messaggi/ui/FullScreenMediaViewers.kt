// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.content.Intent
import android.net.Uri
import android.webkit.MimeTypeMap
import android.widget.MediaController
import android.widget.Toast
import android.widget.VideoView
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.PointerInputScope
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.FileOpening
import io.github.enricof64.eri.messaggi.data.FullImageLoader
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.decodeSampledBitmap
import io.github.enricof64.eri.messaggi.data.parseMxcUrl
import io.github.enricof64.eri.messaggi.data.sanitizeFilename
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.ui.components.FileDownloads
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Every `m.image` message with a real [ChatMessage.mediaUrl] from [messages], in the SAME order
 * the caller passed them in — never re-sorted here. The two real call sites feed different
 * orders on purpose ([ConversationScreen] its own chronological `messages`,
 * [ChatMediaGalleryDialog] its own newest-first `mediaMessages`) and each must page through
 * exactly what the owner is looking at on screen before he taps, not a third order invented here. */
fun imageViewerItems(messages: List<ChatMessage>): List<ChatMessage> =
    messages.filter { it.msgtype == "m.image" && it.mediaUrl != null }

/** Which page [ImageViewerDialog] should open on: the position of the tapped image's own
 * `mxc://` url inside [images]. Matched by url, not [ChatMessage.eventId]: every tap callback
 * between here and the bubble/grid cell that started this (`ImageBubble`'s own `onOpen`, the
 * gallery grid's cell) only ever hands back the url, never the whole [ChatMessage] — matching by
 * eventId would mean widening those signatures too, for a case ([images] holding the exact same
 * `mxc://` url twice, e.g. a forwarded duplicate) narrow enough not to earn that churn. Falls
 * back to the first page, never -1, if the url is somehow not found (defensive only — every real
 * call site builds [images] from the same tap that supplies [tappedMxcUrl]). */
fun initialPageIndexFor(images: List<ChatMessage>, tappedMxcUrl: String): Int =
    images.indexOfFirst { it.mediaUrl == tappedMxcUrl }.coerceAtLeast(0)

/** A Downloads/share filename for an image message. WhatsApp's own saved images follow
 * `IMG-<date>-WAnnnn.jpg`; this app tracks no such counter, so the media id — already unique per
 * `mxc://` url, see [parseMxcUrl] — is used instead and never collides between two different
 * images. */
private fun imageFileName(mxcUrl: String, mimeType: String?): String {
    val mediaId = parseMxcUrl(mxcUrl)?.second?.let(::sanitizeFilename) ?: "image"
    val extension = mimeType?.let { MimeTypeMap.getSingleton().getExtensionFromMimeType(it) } ?: "jpg"
    return "$mediaId.$extension"
}

/** Full-screen image viewer (P1 point 1; WhatsApp-parity restyle: pinch-zoom/pan, swipe between
 * photos, header with back/download/forward). [images] is every image message currently loaded
 * for whichever screen opened this ([imageViewerItems]' own doc on the two call sites' different
 * orders) and [initialIndex] ([initialPageIndexFor]) is which one the owner actually tapped — this
 * dialog never fetches a wider list itself. Each page downsamples to roughly the screen's own
 * pixel size ([decodeSampledBitmap]'s doc) rather than the full original resolution — a 12 MP
 * photo decoded at full size just to show it on a 1080p-ish screen is the textbook way to OOM
 * this — and [HorizontalPager] composes only the current page plus one neighbour each side (see
 * its own `beyondViewportPageCount` below), so swiping through a long gallery never loads more
 * than three full-resolution photos into memory at once. */
@Composable
fun ImageViewerDialog(
    images: List<ChatMessage>,
    initialIndex: Int,
    loader: FullImageLoader,
    mediaFiles: MediaFileCache,
    onDismiss: () -> Unit,
) {
    // Defensive only: every real call site builds `images` from the very tap that opens this
    // dialog, so it is never empty in practice. A zero-page Pager has nothing to show either way.
    if (images.isEmpty()) {
        LaunchedEffect(Unit) { onDismiss() }
        return
    }
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val pagerState = rememberPagerState(initialPage = initialIndex.coerceIn(0, images.lastIndex)) { images.size }
    val downloadedMessage = stringResource(Res.string.image_viewer_downloaded)
    val downloadFailedMessage = stringResource(Res.string.image_viewer_download_failed)
    val shareFailedMessage = stringResource(Res.string.image_viewer_share_failed)
    val shareTitle = stringResource(Res.string.image_viewer_share_title)

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(Color.Black)) {
            Row(
                Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 4.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onDismiss) {
                    Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.close_cd), tint = Color.White)
                }
                Spacer(Modifier.weight(1f))
                IconButton(onClick = {
                    val msg = images.getOrNull(pagerState.currentPage) ?: return@IconButton
                    val mxcUrl = msg.mediaUrl ?: return@IconButton
                    scope.launch {
                        // Separate fetch from the one the visible page already did to decode its
                        // bitmap: [FullImageLoader] deliberately caches nothing (its own doc), and
                        // sharing that in-memory copy across to a save button would mean keeping
                        // every swiped-past photo's full bytes alive just in case — this re-fetch
                        // only happens on an explicit tap, not on every swipe.
                        val bytes = loader.load(mxcUrl)
                        val mime = msg.mediaMimeType ?: "image/jpeg"
                        val ok = bytes != null &&
                            runCatching { FileDownloads.save(context, imageFileName(mxcUrl, mime), mime) { out -> out.write(bytes) } }.isSuccess
                        Toast.makeText(context, if (ok) downloadedMessage else downloadFailedMessage, Toast.LENGTH_SHORT).show()
                    }
                }) {
                    Icon(Icons.Rounded.Download, contentDescription = stringResource(Res.string.image_viewer_download_cd), tint = Color.White)
                }
                IconButton(onClick = {
                    val msg = images.getOrNull(pagerState.currentPage) ?: return@IconButton
                    val mxcUrl = msg.mediaUrl ?: return@IconButton
                    scope.launch {
                        // The SAME MediaFileCache-backed local file [FileOpening] already shares
                        // for an `m.file` attachment — never a second download/FileProvider path.
                        val file = mediaFiles.fileFor(mxcUrl)
                        val filename = imageFileName(mxcUrl, msg.mediaMimeType)
                        val intent = file?.let { FileOpening.shareFileIntent(context, it, filename, msg.mediaMimeType) }
                        if (intent == null) {
                            Toast.makeText(context, shareFailedMessage, Toast.LENGTH_SHORT).show()
                        } else {
                            runCatching { context.startActivity(Intent.createChooser(intent, shareTitle)) }
                                .onFailure { Toast.makeText(context, shareFailedMessage, Toast.LENGTH_SHORT).show() }
                        }
                    }
                }) {
                    Icon(Icons.Rounded.Share, contentDescription = stringResource(Res.string.image_viewer_share_cd), tint = Color.White)
                }
            }
            HorizontalPager(
                state = pagerState,
                // One neighbour kept composed on each side so mid-swipe never shows a blank frame
                // while the next page's own LaunchedEffect fetches it — still nowhere near eagerly
                // loading the whole gallery (see this file's own [ImageViewerDialog] doc).
                beyondViewportPageCount = 1,
                modifier = Modifier.weight(1f).fillMaxWidth(),
            ) { page ->
                val mxcUrl = images[page].mediaUrl
                if (mxcUrl != null) ZoomableImagePage(mxcUrl, loader)
            }
        }
    }
}

/** One [HorizontalPager] page: the pinch-zoom/pan image surface this file's old single-image
 * [ImageViewerDialog] used to be, unchanged apart from living on its own page now — `remember`ing
 * its bitmap/scale/offset keyed on [mxcUrl] so each page keeps (and resets, on a fresh swipe back
 * to a page not yet visited this session) its own zoom state independently of its neighbours. */
@Composable
private fun ZoomableImagePage(mxcUrl: String, loader: FullImageLoader) {
    var bitmap by remember(mxcUrl) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(mxcUrl) { mutableStateOf(false) }
    var scale by remember(mxcUrl) { mutableFloatStateOf(1f) }
    var offsetX by remember(mxcUrl) { mutableFloatStateOf(0f) }
    var offsetY by remember(mxcUrl) { mutableFloatStateOf(0f) }
    val density = LocalDensity.current
    LaunchedEffect(mxcUrl) {
        val bytes = loader.load(mxcUrl)
        if (bytes == null) {
            failed = true
            return@LaunchedEffect
        }
        // A generous fixed cap rather than reading the real display metrics: this runs inside a
        // Dialog with no guaranteed LocalConfiguration yet, and 2048px is already well above what
        // any phone screen needs for a photo filling it.
        val reqPx = with(density) { 2048.dp.toPx().toInt() }
        bitmap = decodeSampledBitmap(bytes, reqPx, reqPx)?.asImageBitmap()
        if (bitmap == null) failed = true
    }
    Box(
        Modifier.fillMaxSize()
            .pointerInput(mxcUrl) {
                detectZoomAndPan(isZoomed = { scale > 1.01f }) { pan, zoom ->
                    val newScale = (scale * zoom).coerceIn(1f, 5f)
                    scale = newScale
                    if (newScale <= 1f) {
                        // Snap back to centred rather than leaving a stale pan offset around for
                        // the next pinch-in to reveal — same reasoning WhatsApp's own viewer
                        // follows (a fully zoomed-out photo is always centred).
                        offsetX = 0f
                        offsetY = 0f
                    } else {
                        offsetX += pan.x
                        offsetY += pan.y
                    }
                }
            },
        contentAlignment = Alignment.Center,
    ) {
        val current = bitmap
        when {
            current != null -> Image(
                current, contentDescription = null, contentScale = ContentScale.Fit,
                modifier = Modifier.fillMaxSize().graphicsLayer(
                    scaleX = scale, scaleY = scale, translationX = offsetX, translationY = offsetY,
                ),
            )
            failed -> Text(stringResource(Res.string.media_load_failed), color = Color.White)
            else -> CircularProgressIndicator(color = Color.White)
        }
    }
}

/** Adapted from [androidx.compose.foundation.gestures.detectTransformGestures] with one
 * behavioural change: a touch is only consumed — which is what blocks [HorizontalPager]'s own
 * swipe-to-next-photo drag, since this `pointerInput` sits on a child INSIDE the pager's content
 * slot — when more than one pointer is down (a pinch) or the image is already zoomed in (panning
 * around it, [isZoomed]). At scale 1 with a single finger, nothing is consumed, so the identical
 * drag bubbles up to the pager untouched: exactly WhatsApp's own behaviour, where swipe moves
 * between photos until you pinch in, and only then does the same gesture pan. Rotation is
 * dropped on purpose — not asked for, and the viewer this replaces never supported it either. */
private suspend fun PointerInputScope.detectZoomAndPan(isZoomed: () -> Boolean, onGesture: (pan: Offset, zoom: Float) -> Unit) {
    awaitEachGesture {
        awaitFirstDown(requireUnconsumed = false)
        do {
            val event = awaitPointerEvent()
            val canceled = event.changes.any { it.isConsumed }
            if (!canceled) {
                val zoomChange = event.calculateZoom()
                val panChange = event.calculatePan()
                val handledHere = event.changes.size > 1 || isZoomed()
                if (handledHere && (zoomChange != 1f || panChange != Offset.Zero)) {
                    onGesture(panChange, zoomChange)
                    event.changes.forEach { if (it.positionChanged()) it.consume() }
                }
            }
        } while (!canceled && event.changes.any { it.pressed })
    }
}

/** Full-screen video player (P1 point 3) — plain `VideoView` + its stock `MediaController`
 * (play/pause/seek bar), not an inline/advanced player (not asked for: "va bene aprire un player
 * a schermo intero semplice"). Downloads to [MediaFileCache] first (that class's doc explains
 * why — no `Range` support on this homeserver, so a live-URL stream would make the controller's
 * own seek bar misbehave); the dialog shows a spinner until that finishes. */
@Composable
fun VideoPlayerDialog(mxcUrl: String, mediaFiles: MediaFileCache, onDismiss: () -> Unit) {
    var fileUri by remember(mxcUrl) { mutableStateOf<Uri?>(null) }
    var failed by remember(mxcUrl) { mutableStateOf(false) }
    LaunchedEffect(mxcUrl) {
        val file = mediaFiles.fileFor(mxcUrl)
        if (file == null) failed = true else fileUri = Uri.fromFile(file)
    }
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black), contentAlignment = Alignment.Center) {
            val uri = fileUri
            when {
                uri != null -> AndroidView(
                    factory = { ctx ->
                        VideoView(ctx).apply {
                            setVideoURI(uri)
                            val controller = MediaController(ctx)
                            controller.setAnchorView(this)
                            setMediaController(controller)
                            setOnPreparedListener { start() }
                        }
                    },
                    modifier = Modifier.fillMaxSize(),
                )
                failed -> Text(stringResource(Res.string.media_load_failed), color = Color.White)
                else -> CircularProgressIndicator(color = Color.White)
            }
        }
    }
}
