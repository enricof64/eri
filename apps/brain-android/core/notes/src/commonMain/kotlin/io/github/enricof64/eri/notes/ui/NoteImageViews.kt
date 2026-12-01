// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Draw
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.notes.resources.Res
import io.github.enricof64.eri.notes.resources.image
import io.github.enricof64.eri.notes.resources.image_remove
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.decodeToImageBitmap
import org.jetbrains.compose.resources.stringResource

/** Images of the notes: decoded once per process (a small LRU), loaded from the server on demand. Android and iOS share it. */
object NoteImagesCache {
    private val cache = LinkedHashMap<String, ImageBitmap>()
    private const val MAX = 24

    fun cached(key: String): ImageBitmap? = cache.remove(key)?.also { cache[key] = it }

    fun put(key: String, bmp: ImageBitmap) {
        cache.remove(key)
        cache[key] = bmp
        while (cache.size > MAX) cache.remove(cache.keys.first())
    }

    /** `%20` and friends: a note's image path as the server wants it. */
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

/**
 * An image line of the note: the picture (rounded, `line` border) or, while it loads / without a connection / for an external
 * link, a placeholder row. [load] fetches the bytes (null = not available). [onOpen] (drawings): tap opens the drawing editor.
 */
@Composable
fun NoteImageView(
    image: NoteDoc.Image,
    cacheKey: String?,
    load: (suspend () -> ByteArray?)?,
    onRemove: (() -> Unit)?,
    onOpen: (() -> Unit)? = null,
    editLabel: String? = null,
    /** Bytes to bitmap: the platform may downsample (Android does, so a 48 MP photo is never decoded whole). */
    decode: (ByteArray) -> ImageBitmap? = { it.decodeToImageBitmap() },
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    val bmp by produceState(cacheKey?.let { NoteImagesCache.cached(it) }, cacheKey) {
        if (value != null || cacheKey == null || load == null) return@produceState
        value = try {
            withContext(Dispatchers.Default) { load()?.let(decode) }?.also { NoteImagesCache.put(cacheKey, it) }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
    }
    Box(Modifier.fillMaxWidth()) {
        val b = bmp
        if (b != null) {
            Image(
                b, contentDescription = image.alt.ifBlank { null },
                contentScale = ContentScale.FillWidth,
                // a drawing is shown whole (its own shape); a photo is capped at 420 dp
                modifier = Modifier.fillMaxWidth()
                    .then(if (onOpen != null) Modifier.aspectRatio(b.width.toFloat() / b.height.coerceAtLeast(1)) else Modifier.heightIn(max = 420.dp))
                    .clip(shape).border(1.dp, c.line, shape)
                    .then(if (onOpen != null) Modifier.clickable(role = Role.Button, onClick = onOpen) else Modifier),
            )
        } else {
            Row(
                Modifier.fillMaxWidth().height(56.dp).clip(shape).background(c.s2).padding(horizontal = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Icon(Icons.Rounded.Image, null, tint = c.t3, modifier = Modifier.size(20.dp))
                Text(image.alt.ifBlank { image.path.substringAfterLast('/') }.ifBlank { stringResource(Res.string.image) },
                    style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(end = 28.dp))
            }
        }
        if (onOpen != null && editLabel != null) {
            Row(
                Modifier.align(Alignment.BottomEnd).padding(8.dp).height(30.dp).clip(CircleShape).background(c.glass)
                    .clickable(role = Role.Button, onClick = onOpen).padding(horizontal = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Icon(Icons.Rounded.Draw, null, tint = c.t1, modifier = Modifier.size(15.dp))
                Text(editLabel, style = BrainType.meta, color = c.t1)
            }
        }
        if (onRemove != null) {
            Box(
                Modifier.align(Alignment.TopEnd).padding(8.dp).size(28.dp).clip(CircleShape).background(c.glass)
                    .clickable(role = Role.Button, onClick = onRemove),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Close, stringResource(Res.string.image_remove), tint = c.t1, modifier = Modifier.size(16.dp)) }
        }
    }
}
