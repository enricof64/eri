// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import java.io.ByteArrayOutputStream

/** Draws one emoji, as large as fits, into a transparent square PNG: the picture a built-in sticker is sent as. */
object EmojiStickerRenderer {
    const val SIZE_PX = 512

    fun render(emoji: String): ByteArray {
        val bitmap = Bitmap.createBitmap(SIZE_PX, SIZE_PX, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = SIZE_PX * 0.78f
            textAlign = Paint.Align.CENTER
        }
        // Centre on the glyph box, not the baseline.
        val metrics = paint.fontMetrics
        val y = SIZE_PX / 2f - (metrics.ascent + metrics.descent) / 2f
        canvas.drawText(emoji, SIZE_PX / 2f, y, paint)
        return ByteArrayOutputStream().use { out ->
            bitmap.compress(Bitmap.CompressFormat.PNG, 100, out)
            bitmap.recycle()
            out.toByteArray()
        }
    }
}
