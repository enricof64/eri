// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.graphics.Bitmap
import android.graphics.BitmapFactory

/**
 * Decodes a picture no larger than needed: a 100-megapixel photo decoded whole is hundreds of MB and ends the app with an
 * `OutOfMemoryError`. The longest side stays at or above [maxSide] (room to zoom), never above twice that.
 */
internal object ImageSampling {
    const val DEFAULT_MAX_SIDE = 4096

    /** The power-of-two `inSampleSize` that brings the longest side of a [width]x[height] picture to [maxSide] or just above. */
    fun sampleSize(width: Int, height: Int, maxSide: Int = DEFAULT_MAX_SIDE): Int {
        var s = 1
        var longest = maxOf(width, height)
        while (longest / 2 >= maxSide) { s *= 2; longest /= 2 }
        return s
    }

    /** The picture in [path], or null when it cannot be decoded (damaged, or still too big for the memory left). */
    fun decode(path: String, maxSide: Int = DEFAULT_MAX_SIDE): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(path, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        var side = maxSide
        repeat(3) {
            try {
                val o = BitmapFactory.Options().apply { inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight, side) }
                return BitmapFactory.decodeFile(path, o)
            } catch (e: OutOfMemoryError) {
                side /= 2   // try again smaller: a blank "cannot show" is better than a crash
            }
        }
        return null
    }
}
