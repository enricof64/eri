package io.github.enricof64.eri.notes.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream

/** Images of the notes: decoded at most once per process (small LRU), loaded from the server on demand. */
object NoteImages {
    private val cache = LruCache<String, ImageBitmap>(24)
    private const val MAX_SIDE = 1600
    private const val UPLOAD_SIDE = 2048
    private const val UPLOAD_AS_IS = 4 * 1024 * 1024
    private val asIs = setOf("image/jpeg", "image/png", "image/webp", "image/gif")

    fun cached(key: String): ImageBitmap? = cache.get(key)

    fun put(key: String, bmp: ImageBitmap) {
        cache.put(key, bmp)
    }

    /** Decodes [bytes] scaled down to [maxSide] (inSampleSize: no full-size bitmap in memory). */
    fun decode(bytes: ByteArray, maxSide: Int = MAX_SIDE): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= maxSide) sample *= 2
        return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })
    }

    /**
     * What to upload for a picked image: as it is when the server takes it and
     * it is small, otherwise re-encoded as JPEG (≤ 2048 px). Null = unreadable.
     */
    suspend fun forUpload(context: Context, uri: Uri): Pair<ByteArray, String>? = withContext(Dispatchers.IO) {
        val cr = context.contentResolver
        val mime = cr.getType(uri)?.lowercase()
        val bytes = runCatching { cr.openInputStream(uri)?.use { it.readBytes() } }.getOrNull() ?: return@withContext null
        if (mime in asIs && bytes.size <= UPLOAD_AS_IS) return@withContext bytes to mime!!
        val bmp = decode(bytes, UPLOAD_SIDE) ?: return@withContext null
        val out = ByteArrayOutputStream()
        bmp.compress(Bitmap.CompressFormat.JPEG, 85, out)
        bmp.recycle()
        out.toByteArray() to "image/jpeg"
    }
}

/**
 * An image line of the note: the picture (rounded, `line` border) or, while
 * it loads / without a connection / for an external link, a placeholder row.
 * [load] fetches the bytes (null = not available).
 */
@Composable
fun NoteImageBlock(
    image: NoteDoc.Image,
    cacheKey: String?,
    load: (suspend () -> ByteArray?)?,
    onRemove: (() -> Unit)?,
    /** A drawing: tap opens it in the drawing editor (null = not editable here). */
    onOpen: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    val bmp by produceState(cacheKey?.let { NoteImages.cached(it) }, cacheKey) {
        if (value != null || cacheKey == null || load == null) return@produceState
        value = try {
            withContext(Dispatchers.IO) { load()?.let { NoteImages.decode(it)?.asImageBitmap() } }
                ?.also { NoteImages.put(cacheKey, it) }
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
                Text(image.alt.ifBlank { image.path.substringAfterLast('/') }.ifBlank { stringResource(R.string.image) },
                    style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(end = 28.dp))
            }
        }
        if (onOpen != null) {
            Row(
                Modifier.align(Alignment.BottomEnd).padding(8.dp).height(30.dp).clip(CircleShape).background(c.glass)
                    .clickable(role = Role.Button, onClick = onOpen).padding(horizontal = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Icon(Icons.Rounded.Draw, null, tint = c.t1, modifier = Modifier.size(15.dp))
                Text(stringResource(R.string.drawing_edit), style = BrainType.meta, color = c.t1)
            }
        }
        if (onRemove != null) {
            Box(
                Modifier.align(Alignment.TopEnd).padding(8.dp).size(28.dp).clip(CircleShape).background(c.glass)
                    .clickable(role = Role.Button, onClick = onRemove),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Close, stringResource(R.string.image_remove), tint = c.t1, modifier = Modifier.size(16.dp)) }
        }
    }
}
