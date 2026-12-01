// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.graphics.Bitmap
import android.graphics.BitmapFactory

/**
 * Decodes [bytes] into a [Bitmap] downsampled to roughly [reqWidth]x[reqHeight] (P1 point 1:
 * full-screen image viewer). A phone photo straight off a WhatsApp/SMS portal can be 12 MP+;
 * decoding it at full resolution just to show it scaled down to the screen is the one-line
 * change that turns "opens the viewer" into an OOM on a long press of several photos in a row.
 * Two-pass decode (bounds only, then the real one with [BitmapFactory.Options.inSampleSize]) is
 * the standard Android pattern for exactly this — see the platform docs on "Loading Large
 * Bitmaps Efficiently". `null` on anything not decodable as an image (corrupt bytes, a `m.image`
 * the bridge mislabelled).
 */
fun decodeSampledBitmap(bytes: ByteArray, reqWidth: Int, reqHeight: Int): Bitmap? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
    if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
    val options = BitmapFactory.Options().apply {
        inSampleSize = calculateInSampleSize(bounds.outWidth, bounds.outHeight, reqWidth, reqHeight)
    }
    return runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options) }.getOrNull()
}

private fun calculateInSampleSize(rawWidth: Int, rawHeight: Int, reqWidth: Int, reqHeight: Int): Int {
    var inSampleSize = 1
    if (rawWidth <= reqWidth && rawHeight <= reqHeight) return inSampleSize
    var halfWidth = rawWidth / 2
    var halfHeight = rawHeight / 2
    while (halfWidth / inSampleSize >= reqWidth && halfHeight / inSampleSize >= reqHeight) {
        inSampleSize *= 2
    }
    return inSampleSize
}
