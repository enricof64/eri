// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.history.HistoryAttachment

/** What a message attachment looks like in the bubble (SPEC §666). */
enum class PreviewKind {
    /** A real picture (server thumbnail, or the bytes just sent from this device). */
    PICTURE,
    /** A document (PDF, Word, Excel, PowerPoint, text): a card with a type badge, the name and the size. */
    FILE_CARD,
    /** Anything else, or an image that cannot be shown as a picture: the small chip. */
    CHIP,
}

/** The family of a document, for the card's badge. [label] is a format acronym, not a translatable word. */
enum class FileFamily(val label: String) { PDF("PDF"), WORD("DOC"), SHEET("XLS"), SLIDES("PPT"), TEXT("TXT"), OTHER("") }

/** Pure rules of the attachment previews: which attachment gets which look, the grid and the size caps. No UI here. */
object AttachmentPreviewRules {
    /** Raster types the platforms decode; HEIC, SVG and the like fall back to the chip. */
    private val RASTER = setOf("image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif", "image/bmp")

    /** A picture just sent is kept in memory only up to these caps (a decoded 12 MP photo is already ~48 MB). */
    const val MAX_LOCAL_FILE_BYTES = 6 * 1024 * 1024
    const val MAX_LOCAL_TOTAL_BYTES = 16L * 1024 * 1024
    const val LOCAL_PREFIX = "local:"

    /** Tile sizes in dp: a single picture is a thumbnail up to 220 x 260; several are square tiles. */
    const val SINGLE_MAX_W_DP = 220
    const val SINGLE_MAX_H_DP = 260
    const val CARD_MAX_W_DP = 220

    fun isRaster(mime: String?): Boolean = mime?.lowercase()?.substringBefore(';')?.trim() in RASTER

    /** The key under which a just-picked picture's bytes are kept, or null when it never gets a local picture. */
    fun localKeyFor(f: PendingAttachment): String? = if (isRaster(f.mime)) LOCAL_PREFIX + f.id else null

    fun isLocalKey(key: String?): Boolean = key != null && key.startsWith(LOCAL_PREFIX)

    /** The key a picture is loaded by: the stored copy's id, else the local key; null = it is not a picture. */
    fun previewKey(a: HistoryAttachment): String? = when {
        a.showsThumb() -> a.id
        a.localKey != null && isRaster(a.mime) -> a.localKey
        else -> null
    }

    fun familyOf(mime: String?, name: String): FileFamily {
        val m = mime?.lowercase()?.substringBefore(';')?.trim().orEmpty()
        val ext = name.substringAfterLast('.', "").lowercase()
        return when {
            m == "application/pdf" || ext == "pdf" -> FileFamily.PDF
            m == "application/msword" || m.contains("wordprocessingml") || m == "application/vnd.oasis.opendocument.text" ||
                ext in setOf("doc", "docx", "odt", "rtf") -> FileFamily.WORD
            m == "application/vnd.ms-excel" || m.contains("spreadsheetml") || m == "application/vnd.oasis.opendocument.spreadsheet" ||
                ext in setOf("xls", "xlsx", "ods", "csv") -> FileFamily.SHEET
            m == "application/vnd.ms-powerpoint" || m.contains("presentationml") || m == "application/vnd.oasis.opendocument.presentation" ||
                ext in setOf("ppt", "pptx", "odp") -> FileFamily.SLIDES
            m == "text/plain" || m == "text/markdown" || ext in setOf("txt", "md") -> FileFamily.TEXT
            else -> FileFamily.OTHER
        }
    }

    /** [hasLoader] false (offline copy, backend without stored files): images stay chips; document cards do not need it. */
    fun kindOf(a: HistoryAttachment, hasLoader: Boolean): PreviewKind = when {
        hasLoader && previewKey(a) != null -> PreviewKind.PICTURE
        familyOf(a.mime, a.name) != FileFamily.OTHER && !(a.kind == "image" || isRaster(a.mime)) -> PreviewKind.FILE_CARD
        else -> PreviewKind.CHIP
    }

    /** Columns of the picture grid for [pictures] pictures: 1, then 2, 3, 2 (a 2x2 block), then 3 from five on. */
    fun gridColumns(pictures: Int): Int = when {
        pictures <= 1 -> 1
        pictures == 4 -> 2
        pictures == 2 -> 2
        else -> 3
    }

    /** Side of a square tile in dp when [pictures] > 1 (0 for a single picture, which keeps its own ratio). */
    fun tileDp(pictures: Int): Int = when (gridColumns(pictures)) { 1 -> 0; 2 -> 120; else -> 88 }

    /** Ratio of a single picture: the known size within 1:2 .. 2.2:1, else [fallback] (a local picture of unknown size). */
    fun ratio(width: Int?, height: Int?, fallback: Float = 4f / 3f): Float {
        val w = width ?: return fallback
        val h = height ?: return fallback
        if (w <= 0 || h <= 0) return fallback
        return (w.toFloat() / h).coerceIn(0.5f, 2.2f)
    }

    /** A vertical drag of at least this many pixels (either way) closes the viewer. */
    const val DISMISS_DRAG_PX = 160f

    fun shouldDismiss(dragY: Float): Boolean = kotlin.math.abs(dragY) >= DISMISS_DRAG_PX
}
