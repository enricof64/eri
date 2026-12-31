// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.IntSize
import io.github.enricof64.eri.ui.components.rememberReduceMotion
import kotlinx.coroutines.launch

/** The arithmetic of the image viewer: pure, so a plain JVM test runs it. Zoom limits and the double tap are the PDF viewer's ([PdfZoom]). */
object ImageZoom {
    /** The pan that keeps the zoomed picture covering the viewport: no more than half of the extra size on each side. */
    fun clampOffset(offset: Offset, scale: Float, size: IntSize): Offset {
        val s = PdfZoom.clamp(scale)
        val maxX = size.width * (s - 1f) / 2f
        val maxY = size.height * (s - 1f) / 2f
        return Offset(offset.x.coerceIn(-maxX, maxX) + 0f, offset.y.coerceIn(-maxY, maxY) + 0f) // + 0f: no negative zero
    }

    /** Whether a gesture belongs to the picture (two fingers, or one finger while zoomed in) rather than to the pager. */
    fun owns(pointers: Int, scale: Float): Boolean = pointers >= 2 || scale > 1.01f
}

/**
 * An image with pinch zoom, pan while zoomed and double tap (1x to 2.5x and back). At 1x one finger is left to the pager, so
 * swiping between files still works. Under reduce-motion the double tap jumps instead of animating.
 */
@Composable
internal fun ZoomableImage(bitmap: ImageBitmap, contentDescription: String, modifier: Modifier = Modifier) {
    var scale by remember(bitmap) { mutableFloatStateOf(PdfZoom.MIN) }
    var offset by remember(bitmap) { mutableStateOf(Offset.Zero) }
    val reduce = rememberReduceMotion()
    val scope = rememberCoroutineScope()
    Image(
        bitmap, contentDescription,
        modifier.fillMaxSize()
            .pointerInput(bitmap) {
                awaitEachGesture {
                    awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                    do {
                        val ev = awaitPointerEvent(PointerEventPass.Initial)
                        val pointers = ev.changes.count { it.pressed }
                        if (ImageZoom.owns(pointers, scale)) {
                            val z = ev.calculateZoom()
                            val pan = ev.calculatePan()
                            if (z != 1f || pan != Offset.Zero) {
                                scale = PdfZoom.clamp(scale * z)
                                offset = ImageZoom.clampOffset(offset + pan, scale, this.size)
                                ev.changes.forEach { it.consume() }
                            }
                        }
                    } while (ev.changes.any { it.pressed })
                }
            }
            .pointerInput(bitmap) {
                val viewport = this.size
                detectTapGestures(onDoubleTap = {
                    val to = PdfZoom.doubleTap(scale)
                    if (reduce) { scale = to; offset = ImageZoom.clampOffset(offset, to, viewport) }
                    else scope.launch {
                        val from = scale
                        Animatable(0f).animateTo(1f, tween(200)) {
                            scale = from + (to - from) * value
                            offset = ImageZoom.clampOffset(offset, scale, viewport)
                        }
                    }
                })
            }
            .graphicsLayer { scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y },
        contentScale = ContentScale.Fit,
    )
}
