package io.github.enricof64.eri.notes.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.notes.R
import java.io.ByteArrayOutputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Images of the notes: decoded at most once per process (small LRU), loaded from the server on demand. */
object NoteImages {
    private const val MAX_SIDE = 1600
    private const val UPLOAD_SIDE = 2048
    private const val UPLOAD_AS_IS = 4 * 1024 * 1024
    private val asIs = setOf("image/jpeg", "image/png", "image/webp", "image/gif")

    fun cached(key: String): ImageBitmap? = NoteImagesCache.cached(key)

    fun put(key: String, bmp: ImageBitmap) = NoteImagesCache.put(key, bmp)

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
 * An image line of the note: the shared [NoteImageView] with Android's decoder (downsampled) and strings; see there.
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
    NoteImageView(
        image, cacheKey, load, onRemove, onOpen,
        editLabel = stringResource(R.string.drawing_edit),
        decode = { NoteImages.decode(it)?.asImageBitmap() },
    )
}
