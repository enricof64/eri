// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.vision

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.graphics.Matrix
import android.net.Uri
import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.assist.vision.ImageSizing
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import io.github.enricof64.eri.shared.assist.vision.ImageSpec
import java.io.ByteArrayOutputStream

/**
 * Riduzione + JPEG per tutto ciò che parte verso ERI (SPEC §1.3: lato lungo
 * ≤ 1024 px, default 896, qualità ~80). La ricodifica con `Bitmap.compress`
 * NON copia i metadati: l'EXIF (posizione GPS, modello del telefono, data)
 * dell'originale non esce mai. I conti delle dimensioni stanno in shared
 * ([ImageSizing]), coi test.
 *
 * Tutte le funzioni sono bloccanti: chiamarle fuori dal main thread.
 */
object Jpeg {

    fun encode(
        bitmap: Bitmap,
        source: ImageSource,
        rotationDegrees: Int = 0,
        maxLongSide: Int = ImageSpec.MAX_LONG_SIDE,
        quality: Int = ImageSpec.JPEG_QUALITY,
    ): ImageAttachment {
        // Lo screenshot dell'Assist può essere una bitmap HARDWARE: si scala e si
        // comprime solo una copia software.
        val soft = if (bitmap.config == Bitmap.Config.HARDWARE) bitmap.copy(Bitmap.Config.ARGB_8888, false) else bitmap
        val size = ImageSizing.fit(soft.width, soft.height, maxLongSide)
        val m = Matrix().apply {
            postScale(size.width.toFloat() / soft.width, size.height.toFloat() / soft.height)
            if (rotationDegrees % 360 != 0) postRotate(rotationDegrees.toFloat())
        }
        val out = if (m.isIdentity) soft else Bitmap.createBitmap(soft, 0, 0, soft.width, soft.height, m, true)
        val bytes = ByteArrayOutputStream(64 * 1024).use { s ->
            out.compress(Bitmap.CompressFormat.JPEG, quality, s)
            s.toByteArray()
        }
        val w = out.width
        val h = out.height
        if (out !== soft && out !== bitmap) out.recycle()
        if (soft !== bitmap) soft.recycle()
        return ImageAttachment(bytes, source, w, h)
    }

    /**
     * Foto dalla galleria (Photo Picker) o dalla fotocamera (file del
     * FileProvider). ImageDecoder applica da solo la rotazione EXIF e decodifica
     * già alla dimensione giusta, senza caricare i 50 MP dell'originale.
     */
    fun fromUri(context: Context, uri: Uri, source: ImageSource): ImageAttachment {
        val bitmap = ImageDecoder.decodeBitmap(ImageDecoder.createSource(context.contentResolver, uri)) { decoder, info, _ ->
            decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            val fit = ImageSizing.fit(info.size.width, info.size.height)
            decoder.setTargetSize(fit.width, fit.height)
        }
        return try { encode(bitmap, source) } finally { bitmap.recycle() }
    }

    /** Miniatura per la chat e per l'anteprima prima dell'invio. */
    fun thumbnail(image: ImageAttachment, maxSide: Int = 320): Bitmap? {
        val opts = BitmapFactory.Options().apply {
            inSampleSize = ImageSizing.sampleSize(image.width, image.height, maxSide)
        }
        return BitmapFactory.decodeByteArray(image.jpeg, 0, image.jpeg.size, opts)
    }
}
