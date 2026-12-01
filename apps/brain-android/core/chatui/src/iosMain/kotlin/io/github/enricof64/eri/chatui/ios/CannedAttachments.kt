// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.ios

import androidx.compose.ui.graphics.toComposeImageBitmap
import io.github.enricof64.eri.chat.data.PendingAttachment
import org.jetbrains.skia.EncodedImageFormat
import org.jetbrains.skia.Image as SkiaImage
import org.jetbrains.skia.Paint
import org.jetbrains.skia.Surface
import platform.Foundation.NSUUID

/**
 * DEBUG SEAM (`-eriDevCanned YES`, debug builds only): what the pickers return on a simulator that has no camera and where the
 * system pickers cannot be tapped from a script: generated pictures and two small files, written like real picks.
 */
internal object CannedAttachments {
    private val colors = listOf(0xFF3B6FD4.toInt(), 0xFFD4793B.toInt(), 0xFF3BA17A.toInt(), 0xFF9B4FC8.toInt(), 0xFFC84F6B.toInt())

    fun photos(max: Int, name: String? = null): List<PendingAttachment> = (0 until minOf(max, 2)).mapNotNull { i ->
        val surface = Surface.makeRasterN32Premul(480, 320)
        val canvas = surface.canvas
        canvas.clear(colors[i % colors.size])
        canvas.drawCircle(240f, 160f, 90f, Paint().apply { color = 0x55FFFFFF })
        val jpeg = surface.makeImageSnapshot().encodeToData(EncodedImageFormat.JPEG, 85)?.bytes ?: return@mapNotNull null
        val fileName = name ?: "photo-${i + 1}.jpg"
        val path = AttachStore.write(fileName, jpeg) ?: return@mapNotNull null
        val thumb = runCatching { SkiaImage.makeFromEncoded(jpeg).toComposeImageBitmap() }.getOrNull()
        PendingAttachment(NSUUID().UUIDString, path, fileName, "image/jpeg", jpeg.size.toLong(), thumb)
    }

    fun files(max: Int): List<PendingAttachment> = listOf(
        Triple("contract.pdf", "application/pdf", "%PDF-1.4\n% canned file for screenshots\n"),
        Triple("notes.txt", "text/plain", "Canned notes for a screenshot run.\n"),
    ).take(max).mapNotNull { (name, mime, body) ->
        val bytes = body.encodeToByteArray()
        val path = AttachStore.write(name, bytes) ?: return@mapNotNull null
        PendingAttachment(NSUUID().UUIDString, path, name, mime, bytes.size.toLong())
    }
}
