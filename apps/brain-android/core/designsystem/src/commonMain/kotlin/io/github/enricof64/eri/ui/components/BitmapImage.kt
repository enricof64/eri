// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.BrokenImage
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Decoded pictures, kept per process in a small LRU (a Markdown page with a few dozen screenshots must not decode them again at
 * every scroll). The notes and the wiki share it; each names its keys by profile/space/path so two sources never collide.
 */
object ImageBitmapCache {
    private val cache = LinkedHashMap<String, ImageBitmap>()
    private const val MAX = 24

    fun cached(key: String): ImageBitmap? = cache.remove(key)?.also { cache[key] = it }

    fun put(key: String, bmp: ImageBitmap) {
        cache.remove(key)
        cache[key] = bmp
        while (cache.size > MAX) cache.remove(cache.keys.first())
    }

    fun clear() = cache.clear()

    /** `%20` and friends: a path as the server wants it. */
    fun decodePath(path: String): String {
        if ('%' !in path) return path
        val out = ArrayList<Byte>()
        var i = 0
        while (i < path.length) {
            val ch = path[i]
            val hex = if (ch == '%' && i + 3 <= path.length) path.substring(i + 1, i + 3).toIntOrNull(16) else null
            if (hex != null) { out.add(hex.toByte()); i += 3 }
            else { ch.toString().encodeToByteArray().forEach { out.add(it) }; i++ }
        }
        return out.toByteArray().decodeToString()
    }
}

/** What a [BitmapImage] says to a screen reader and on its buttons; the host passes its own translated strings. */
data class BitmapImageLabels(val zoom: String, val close: String, val missing: String, val retry: String)

/**
 * A picture that arrives as bytes (an authenticated route): a calm placeholder while it loads, the picture rounded with a hairline
 * border when it is there (tap = full screen with pinch zoom), and a quiet «not available» row with a retry when it is not.
 * [load] returns the bytes or null; [decode] turns them into a bitmap (the host chooses, so the platform can downsample).
 */
@Composable
fun BitmapImage(
    cacheKey: String,
    load: suspend () -> ByteArray?,
    alt: String,
    labels: BitmapImageLabels,
    decode: (ByteArray) -> ImageBitmap?,
    modifier: Modifier = Modifier,
    maxHeight: Dp = 420.dp,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(12.dp)
    var attempt by remember(cacheKey) { mutableIntStateOf(0) }
    var zoomed by remember(cacheKey) { mutableStateOf(false) }
    // null = still loading, FAILED marker = not available
    val state by produceState<Any?>(ImageBitmapCache.cached(cacheKey), cacheKey, attempt) {
        if (value is ImageBitmap) return@produceState
        value = null
        value = try {
            val bmp = withContext(Dispatchers.Default) { load()?.let(decode) }
            if (bmp != null) ImageBitmapCache.put(cacheKey, bmp)
            bmp ?: Failed
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            Failed
        }
    }
    when (val s = state) {
        is ImageBitmap -> {
            Image(
                s, contentDescription = alt.ifBlank { null },
                contentScale = ContentScale.Fit,
                modifier = modifier.fillMaxWidth().heightIn(max = maxHeight).clip(shape).border(1.dp, c.line, shape)
                    .clickable(role = Role.Button, onClickLabel = labels.zoom) { zoomed = true },
            )
            if (zoomed) ZoomDialog(s, alt, labels.close) { zoomed = false }
        }
        null -> Box(modifier.fillMaxWidth().heightIn(min = 96.dp).clip(shape).background(c.s2), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Image, null, Modifier.size(24.dp), tint = c.t3)
        }
        else -> Row(
            modifier.fillMaxWidth().clip(shape).background(c.s2).clickable(role = Role.Button, onClickLabel = labels.retry) { attempt++ }.padding(12.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Icon(Icons.Rounded.BrokenImage, null, Modifier.size(20.dp), tint = c.t3)
            Text(alt.ifBlank { labels.missing }, style = BrainType.meta, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Icon(Icons.Rounded.Refresh, null, Modifier.size(18.dp), tint = c.t3)
        }
    }
}

private object Failed

/** Full-screen view of one picture: pinch to zoom, drag to pan, double tap toggles, the X (or back) closes. */
@Composable
fun ZoomDialog(image: ImageBitmap, alt: String, closeLabel: String, onClose: () -> Unit) {
    var scale by remember { mutableStateOf(1f) }
    var dx by remember { mutableStateOf(0f) }
    var dy by remember { mutableStateOf(0f) }
    val state = rememberTransformableState { zoom, pan, _ ->
        scale = (scale * zoom).coerceIn(1f, 6f)
        if (scale > 1f) { dx += pan.x; dy += pan.y } else { dx = 0f; dy = 0f }
    }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false, dismissOnClickOutside = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.92f))) {
            Image(
                image, contentDescription = alt.ifBlank { null }, contentScale = ContentScale.Fit,
                modifier = Modifier.fillMaxSize().padding(8.dp)
                    .transformable(state)
                    .pointerInput(Unit) { detectTapGestures(onDoubleTap = { if (scale > 1f) { scale = 1f; dx = 0f; dy = 0f } else scale = 2.5f }) }
                    .graphicsLayer { scaleX = scale; scaleY = scale; translationX = dx; translationY = dy },
            )
            Box(
                Modifier.align(Alignment.TopEnd).padding(16.dp).size(44.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.55f))
                    .clickable(role = Role.Button, onClickLabel = closeLabel, onClick = onClose),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Close, closeLabel, tint = Color.White, modifier = Modifier.size(22.dp)) }
        }
    }
}
