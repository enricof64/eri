// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.vision

import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi
import kotlin.math.max
import kotlin.math.roundToInt

/** Da dove viene un'immagine mandata a ERI (campo `source` di `screenshot`, SPEC §1.3). */
@Serializable
enum class ImageSource(val wire: String) {
    @SerialName("screen") SCREEN("screen"),
    @SerialName("camera") CAMERA("camera"),
    @SerialName("gallery") GALLERY("gallery"),
}

/** Parametri del JPEG che parte dal telefono (SPEC §1.3: lato lungo ≤ 1024 px). */
object ImageSpec {
    const val MAX_LONG_SIDE = 896
    const val HARD_MAX_LONG_SIDE = 1024
    const val JPEG_QUALITY = 80
    const val MIME = "image/jpeg"
}

/**
 * Un'immagine pronta per il server: JPEG già ridotto e senza EXIF (la
 * ricodifica di Android non copia i metadati: niente GPS né modello del telefono).
 */
class ImageAttachment(
    val jpeg: ByteArray,
    val source: ImageSource,
    val width: Int,
    val height: Int,
) {
    @OptIn(ExperimentalEncodingApi::class)
    fun toMessage(turnId: String): ClientMessage.Screenshot =
        ClientMessage.Screenshot(turnId = turnId, mime = ImageSpec.MIME, dataB64 = Base64.encode(jpeg), source = source.wire)

    override fun toString() = "ImageAttachment(${source.wire}, ${width}x$height, ${jpeg.size} B)"
}

data class PixelSize(val width: Int, val height: Int)

/** Conti del ridimensionamento, senza Bitmap: provati dai test, usati da Android. */
object ImageSizing {

    /** Dimensione finale con il lato lungo al massimo [maxLongSide], proporzioni tenute; mai ingrandire. */
    fun fit(width: Int, height: Int, maxLongSide: Int = ImageSpec.MAX_LONG_SIDE): PixelSize {
        require(width > 0 && height > 0) { "dimensioni non valide: ${width}x$height" }
        val limit = maxLongSide.coerceIn(1, ImageSpec.HARD_MAX_LONG_SIDE)
        val long = max(width, height)
        if (long <= limit) return PixelSize(width, height)
        val scale = limit.toDouble() / long
        return PixelSize(
            (width * scale).roundToInt().coerceAtLeast(1),
            (height * scale).roundToInt().coerceAtLeast(1),
        )
    }

    /**
     * `inSampleSize` per decodificare un file grande senza caricare tutti i
     * pixel: la potenza di 2 più grande che lascia il lato lungo ≥ [target].
     */
    fun sampleSize(width: Int, height: Int, target: Int = ImageSpec.MAX_LONG_SIDE): Int {
        var s = 1
        val long = max(width, height)
        while (long / (s * 2) >= target) s *= 2
        return s
    }
}
