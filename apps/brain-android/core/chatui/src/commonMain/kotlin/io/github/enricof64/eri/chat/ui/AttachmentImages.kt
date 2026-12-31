// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.attachment_gone
import io.github.enricof64.eri.chatui.resources.attachment_image_cd
import io.github.enricof64.eri.chatui.resources.attachment_viewer_close
import io.github.enricof64.eri.chatui.resources.attachment_viewer_open_with
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.shared.history.HistoryAttachment
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.decodeToImageBitmap
import org.jetbrains.compose.resources.stringResource

/**
 * SPEC §666: loads the pictures of sent attachments with the session's own authentication. [fetch] returns the bytes
 * (thumb or original); decoded thumbnails are kept in memory only (a small LRU, at most [MAX_THUMBS]), originals are
 * not kept at all. Nothing is written to disk and nothing here knows a URL.
 */
class AttachmentImageLoader(
    /** The bytes of a picture just sent from this device (a `localKey`, memory only); null = gone. */
    private val local: (key: String) -> ByteArray? = { null },
    private val fetch: suspend (id: String, thumb: Boolean) -> ByteArray,
) {
    private val thumbs = LinkedHashMap<String, ImageBitmap>()

    /** What is already decoded for [id]'s thumbnail, without touching the network. */
    fun cached(id: String): ImageBitmap? = thumbs[id]?.also { thumbs.remove(id); thumbs[id] = it }

    /** The picture, or null when it cannot be had (gone, offline, undecodable): the caller falls back to the chip. */
    suspend fun load(id: String, thumb: Boolean): ImageBitmap? {
        if (thumb) cached(id)?.let { return it }
        val isLocal = AttachmentPreviewRules.isLocalKey(id)
        val bmp = try {
            val bytes = if (isLocal) local(id) ?: return null else fetch(id, thumb)
            withContext(Dispatchers.Default) { bytes.decodeToImageBitmap() }
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (_: Exception) {
            return null
        }
        // a local picture is a full-size decode: it is not kept in the thumbnail LRU
        if (thumb && !isLocal) {
            thumbs[id] = bmp
            while (thumbs.size > MAX_THUMBS) thumbs.remove(thumbs.keys.first())
        }
        return bmp
    }

    companion object { const val MAX_THUMBS = 48 }
}

/** SPEC §666: a sent attachment shows as a picture when it is a raster image with a stored copy, a thumb and a known size. */
fun HistoryAttachment.showsThumb(): Boolean =
    available && thumb && !id.isNullOrBlank() && (kind == "image" || mime?.startsWith("image/") == true) && (width ?: 0) > 0 && (height ?: 0) > 0

/** Aspect ratio of a thumbnail, kept in a sensible band so a panorama or a receipt does not take the screen. */
fun HistoryAttachment.thumbRatio(): Float = ((width ?: 4).toFloat() / (height ?: 3).coerceAtLeast(1)).coerceIn(0.5f, 2.2f)

/**
 * The picture in the bubble, loaded when it comes on screen. [tileDp] > 0 = a square tile of a grid (cropped); 0 = a single
 * picture at its own ratio (max 220x260 dp). A placeholder shows while it loads; [onFailed] draws the plain chip instead.
 */
@Composable
fun AttachmentThumb(a: HistoryAttachment, loader: AttachmentImageLoader, onOpen: () -> Unit, tileDp: Int = 0, onFailed: @Composable () -> Unit) {
    val key = AttachmentPreviewRules.previewKey(a) ?: return
    var bmp by remember(key) { mutableStateOf(loader.cached(key)) }
    var failed by remember(key) { mutableStateOf(false) }
    LaunchedEffect(key) { if (bmp == null) { bmp = loader.load(key, thumb = true); failed = bmp == null } }
    if (failed) { onFailed(); return }
    val cd = stringResource(Res.string.attachment_image_cd, a.name)
    val shape = if (tileDp > 0) Modifier.size(tileDp.dp) else {
        val loaded = bmp
        val ratio = if (a.width != null && a.height != null) a.thumbRatio()
            else AttachmentPreviewRules.ratio(loaded?.width, loaded?.height)
        Modifier.widthIn(max = AttachmentPreviewRules.SINGLE_MAX_W_DP.dp).heightIn(max = AttachmentPreviewRules.SINGLE_MAX_H_DP.dp).aspectRatio(ratio)
    }
    Box(
        shape.clip(RoundedCornerShape(Radii.row)).background(BrainTheme.colors.s2)
            .clickable(role = Role.Button, onClickLabel = cd, onClick = onOpen)
            .semantics { contentDescription = cd },
    ) {
        bmp?.let { Image(it, null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
    }
}

/** Full-screen viewer of the pictures of one message: swipe between them, pinch to zoom, drag to pan, double tap to reset. */
@Composable
fun AttachmentImageViewer(
    images: List<HistoryAttachment>, start: Int, loader: AttachmentImageLoader,
    /** «Open in another app» (the system's own share and save): given the shown picture; null, or no stored copy = not offered. */
    onOpenExternal: ((HistoryAttachment) -> Unit)? = null,
    onDismiss: () -> Unit,
) {
    val pager = rememberPagerState(initialPage = start.coerceIn(0, (images.size - 1).coerceAtLeast(0))) { images.size }
    var zoomed by remember { mutableStateOf(false) }
    val close = stringResource(Res.string.attachment_viewer_close)
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false, dismissOnClickOutside = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black)) {
            HorizontalPager(pager, Modifier.fillMaxSize(), userScrollEnabled = !zoomed, key = { AttachmentPreviewRules.previewKey(images[it]) ?: it }) { page ->
                ZoomableImage(images[page], loader, active = pager.currentPage == page, onDismiss = onDismiss) { z -> if (pager.currentPage == page) zoomed = z }
            }
            if (images.size > 1) {
                Text("${pager.currentPage + 1}/${images.size}", color = Color.White, modifier = Modifier.align(Alignment.TopCenter).padding(top = 22.dp))
            }
            val shown = images.getOrNull(pager.currentPage)
            if (onOpenExternal != null && shown != null && shown.available) {
                val openCd = stringResource(Res.string.attachment_viewer_open_with)
                IconButton(onClick = { onOpenExternal(shown) }, modifier = Modifier.align(Alignment.TopStart).padding(8.dp).semantics { contentDescription = openCd }) {
                    Icon(Icons.Rounded.OpenInBrowser, null, Modifier.size(24.dp), tint = Color.White)
                }
            }
            IconButton(onClick = onDismiss, modifier = Modifier.align(Alignment.TopEnd).padding(8.dp).semantics { contentDescription = close }) {
                Icon(Icons.Rounded.Close, null, Modifier.size(26.dp), tint = Color.White)
            }
        }
    }
}

@Composable
private fun ZoomableImage(a: HistoryAttachment, loader: AttachmentImageLoader, active: Boolean, onDismiss: () -> Unit, onZoomed: (Boolean) -> Unit) {
    val id = AttachmentPreviewRules.previewKey(a) ?: return
    // the thumbnail is on screen at once if the bubble had it; the original replaces it when it arrives
    var bmp by remember(id) { mutableStateOf(loader.cached(id)) }
    var gone by remember(id) { mutableStateOf(false) }
    LaunchedEffect(id) {
        val full = loader.load(id, thumb = false)
        if (full != null) bmp = full else if (bmp == null) gone = true
    }
    var scale by remember { mutableFloatStateOf(1f) }
    var dragY by remember { mutableFloatStateOf(0f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    var size by remember { mutableStateOf(androidx.compose.ui.unit.IntSize.Zero) }
    LaunchedEffect(active) { if (!active) { scale = 1f; offset = Offset.Zero } }
    LaunchedEffect(scale) { onZoomed(scale > 1.01f) }
    fun clamp(o: Offset, s: Float): Offset {
        val mx = size.width * (s - 1f) / 2f; val my = size.height * (s - 1f) / 2f
        return Offset(o.x.coerceIn(-mx, mx), o.y.coerceIn(-my, my))
    }
    val cd = stringResource(Res.string.attachment_image_cd, a.name)
    Box(
        Modifier.fillMaxSize().onSizeChanged { size = it }
            .pointerInput(Unit) { detectTapGestures(onDoubleTap = { scale = 1f; offset = Offset.Zero }) }
            .pointerInput(Unit) {
                awaitEachGesture {
                    awaitFirstDown(requireUnconsumed = false)
                    var drag = Offset.Zero
                    do {
                        val ev = awaitPointerEvent()
                        // one finger at 1x is the pager's swipe: only a pinch, or a drag while zoomed, is ours
                        if (ev.changes.size > 1 || scale > 1f) {
                            val ns = (scale * ev.calculateZoom()).coerceIn(1f, 5f)
                            offset = if (ns <= 1f) Offset.Zero else clamp(offset + ev.calculatePan(), ns)
                            scale = ns
                            ev.changes.forEach { if (it.positionChanged()) it.consume() }
                        } else if (ev.changes.size == 1) {
                            // swipe to dismiss: a clearly vertical one-finger drag at 1x (horizontal stays the pager's)
                            drag += ev.calculatePan()
                            if (kotlin.math.abs(drag.y) > 24f && kotlin.math.abs(drag.y) > kotlin.math.abs(drag.x) * 1.5f) {
                                dragY = drag.y
                                ev.changes.forEach { if (it.positionChanged()) it.consume() }
                            }
                        }
                    } while (ev.changes.any { it.pressed })
                    val dismiss = AttachmentPreviewRules.shouldDismiss(dragY)
                    dragY = 0f
                    if (dismiss) onDismiss()
                }
            },
        contentAlignment = Alignment.Center,
    ) {
        val b = bmp
        if (b != null) {
            Image(b, cd, Modifier.fillMaxSize().graphicsLayer { scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y + dragY },
                contentScale = ContentScale.Fit)
        } else if (gone) {
            Text(stringResource(Res.string.attachment_gone), color = Color.White)
        }
    }
}
