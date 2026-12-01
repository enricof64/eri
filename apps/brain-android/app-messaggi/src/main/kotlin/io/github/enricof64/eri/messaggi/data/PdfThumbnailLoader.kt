// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.graphics.Bitmap
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import androidx.core.graphics.createBitmap
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Renders the first page of an already-downloaded PDF (via [MediaFileCache]) to a small bitmap
 * thumbnail, for [io.github.enricof64.eri.messaggi.ui.FileBubble]'s PDF preview. Uses
 * `android.graphics.pdf.PdfRenderer` directly — API 21+, this module's `minSdk` is 31, so no
 * version gating and no third-party PDF library are needed.
 *
 * Deliberately takes a local [File], never an `mxc://` url it would fetch itself: `PdfRenderer`
 * needs a real [ParcelFileDescriptor] over the COMPLETE file (it opens the cross-reference table
 * to find page objects, and that table can sit anywhere in the byte stream — there is no "render
 * from just the first few KB" shortcut the way there might be for some other formats). Deciding
 * WHETHER a full download is worth paying for, before a file is locally available, is
 * [io.github.enricof64.eri.messaggi.ui.FileBubble]'s job, not this class's — see that function's
 * own doc for the "no silent bulk download" reasoning this split exists to protect.
 *
 * Caching mirrors [ImageThumbnailLoader]'s shape (a bounded `LinkedHashMap` LRU, keyed by `mxc://`
 * url) but with a much smaller [MAX_ENTRIES]: a decoded [Bitmap] here is ARGB_8888 at
 * [THUMB_WIDTH_PX] wide, which is already several times the byte footprint of an image thumbnail's
 * compressed JPEG/PNG bytes — caching as many of these as [ImageThumbnailLoader] caches raw bytes
 * would be a much bigger permanent memory footprint for a feature that is opt-in per bubble (see
 * [MediaFileCache.cachedFileFor]'s doc), not something every scrolled-past PDF pays for.
 */
class PdfThumbnailLoader {
    private val cache = object : LinkedHashMap<String, Bitmap>(MAX_ENTRIES, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Bitmap>?): Boolean = size > MAX_ENTRIES
    }
    private val lock = Any()

    /** `null` for anything `PdfRenderer` chokes on — an encrypted PDF, a malformed one, or a
     * genuine zero-page document all land here exactly like [ImageThumbnailLoader.load]'s own
     * contract: the bubble shows its icon fallback instead, never a crash. [file] is assumed to
     * already be the FULL downloaded file (the caller's job, see this class's own doc). */
    suspend fun load(mxcUrl: String, file: File): Bitmap? {
        synchronized(lock) { cache[mxcUrl] }?.let { return it }
        return withContext(Dispatchers.IO) {
            runCatching { renderFirstPage(file) }.getOrNull()
        }?.also { synchronized(lock) { cache[mxcUrl] = it } }
    }

    private fun renderFirstPage(file: File): Bitmap? {
        ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY).use { fd ->
            PdfRenderer(fd).use { renderer ->
                if (renderer.pageCount <= 0) return null
                renderer.openPage(0).use { page ->
                    // Scaled to a chat-bubble-sized preview, not the page's own DPI (which for a
                    // scanned document can be large enough to make a full-resolution render both
                    // slow and pointless at this display size) — same target width
                    // [ImageThumbnailLoader] already uses for its own thumbnails ([THUMB_WIDTH_PX]
                    // mirrors that class's `THUMB_SIZE_PX`), so a PDF preview and an image
                    // thumbnail read as the same visual weight in a scrollback full of both.
                    val scale = THUMB_WIDTH_PX.toFloat() / page.width
                    val height = (page.height * scale).toInt().coerceAtLeast(1)
                    val bitmap = createBitmap(THUMB_WIDTH_PX, height, Bitmap.Config.ARGB_8888)
                    page.render(bitmap, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                    return bitmap
                }
            }
        }
    }

    private companion object {
        const val THUMB_WIDTH_PX = 480
        const val MAX_ENTRIES = 16
    }
}
