package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Canvas
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Paint
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.decodeToImageBitmap

/** A small least-recently-used map (SPEC §501): the News images kept for the session. Pure, tested in `NewsImageCacheTest`. */
class Lru<K, V>(private val max: Int) {
    private val map = LinkedHashMap<K, V>()
    val size: Int get() = map.size

    /** The value, now the most recently used; null = not kept. */
    operator fun get(key: K): V? {
        val v = map.remove(key) ?: return null
        map[key] = v
        return v
    }

    fun put(key: K, value: V) {
        map.remove(key)
        map[key] = value
        while (map.size > max) map.remove(map.keys.first())
    }

    fun clear() = map.clear()
}

/** The source rectangle of a centre crop that fills a [dw]×[dh] target (the «cover» crop of Android's `cropped`). Pure, tested. */
data class CropRect(val x: Int, val y: Int, val w: Int, val h: Int)

fun centreCrop(sw: Int, sh: Int, dw: Int, dh: Int): CropRect {
    if (sw <= 0 || sh <= 0 || dw <= 0 || dh <= 0) return CropRect(0, 0, maxOf(sw, 1), maxOf(sh, 1))
    // keep the target's aspect: compare sw/sh with dw/dh without floats
    return if (sw.toLong() * dh > sh.toLong() * dw) {
        val w = (sh.toLong() * dw / dh).toInt().coerceIn(1, sw)
        CropRect((sw - w) / 2, 0, w, sh)
    } else {
        val h = (sw.toLong() * dh / dw).toInt().coerceIn(1, sh)
        CropRect(0, (sh - h) / 2, sw, h)
    }
}

/** A decoded image drawn into a [dw]×[dh] bitmap, centre-cropped: what is kept, never the full-size decode. */
private fun ImageBitmap.cropped(dw: Int, dh: Int): ImageBitmap {
    val r = centreCrop(width, height, dw, dh)
    val out = ImageBitmap(dw, dh)
    Canvas(out).drawImageRect(
        this, srcOffset = IntOffset(r.x, r.y), srcSize = IntSize(r.w, r.h),
        dstOffset = IntOffset.Zero, dstSize = IntSize(dw, dh), paint = Paint().apply { filterQuality = FilterQuality.Medium },
    )
    return out
}

/**
 * The story images of ERI News on iOS (SPEC §501), the behaviour of Android's `NewsThumbs`: they come through the server
 * (`/v1/news/image/{id}`, the phone never contacts the image's site), are cropped down at once (a [THUMB]-px square for a row,
 * a [WIDE_W]×[WIDE_H] crop for the top story; the full-size decode is dropped), and at most [MAX] thumbnails / [MAX_WIDE] wide
 * ones are kept; a download over [MAX_BYTES] is skipped. Unlike Android's disk cache this one lives for the session (there is no
 * shared file store in `commonMain`), so a relaunch fetches again; an id with no usable image is not asked twice, a network
 * error is. Touched only from the UI's coroutines (the main dispatcher): decoding alone runs on `Dispatchers.Default`.
 */
object NewsImages {
    const val MAX = 24
    const val MAX_WIDE = 4
    const val MAX_BYTES = 3 * 1024 * 1024
    const val THUMB = 192
    const val WIDE_W = 640
    const val WIDE_H = 320
    private val thumbs = Lru<Long, ImageBitmap>(MAX)
    private val wides = Lru<Long, ImageBitmap>(MAX_WIDE)
    private val none = HashSet<Long>()
    private var owner: String? = null

    /** The cache belongs to one profile: another one starts it empty, so a story id never shows another account's image. */
    fun use(profileKey: String) {
        if (owner != profileKey) { owner = profileKey; thumbs.clear(); wides.clear(); none.clear() }
    }

    fun peek(profileKey: String, id: Long, wide: Boolean): ImageBitmap? { use(profileKey); return (if (wide) wides else thumbs)[id] }

    suspend fun load(backend: SectionsBackend, profileKey: String, id: Long, wide: Boolean): ImageBitmap? {
        use(profileKey)
        val cache = if (wide) wides else thumbs
        cache[id]?.let { return it }
        if (id in none) return null
        val bytes = try { backend.newsImage(id) } catch (e: CancellationException) { throw e } catch (e: Exception) { return null }
        if (bytes == null || bytes.isEmpty() || bytes.size > MAX_BYTES) { none += id; return null }
        val bmp = withContext(Dispatchers.Default) {
            runCatching { bytes.decodeToImageBitmap().let { if (wide) it.cropped(WIDE_W, WIDE_H) else it.cropped(THUMB, THUMB) } }.getOrNull()
        }
        if (bmp == null) none += id else if (owner == profileKey) cache.put(id, bmp)   // a profile switch while decoding drops it
        return bmp
    }
}

/** The image of a story, cropped to fill [modifier] ([wide] = the top story's 2:1 crop); the placeholder colour shows while it loads or when there is none. */
@Composable
internal fun NewsImage(backend: SectionsBackend, profileKey: String, id: Long, modifier: Modifier = Modifier, wide: Boolean = false, radius: Int = 10) {
    val bmp by produceState<ImageBitmap?>(null, backend, profileKey, id, wide) {
        value = NewsImages.peek(profileKey, id, wide) ?: NewsImages.load(backend, profileKey, id, wide)
    }
    Box(modifier.clip(androidx.compose.foundation.shape.RoundedCornerShape(radius.dp)).background(BrainTheme.colors.s2)) {
        bmp?.let { Image(it, contentDescription = null, modifier = Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
    }
}
