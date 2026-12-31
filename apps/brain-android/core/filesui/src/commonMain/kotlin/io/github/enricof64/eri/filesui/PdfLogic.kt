// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

/**
 * The logic of the PDF viewer that needs no platform: zoom limits, the width a page is drawn at, the page-jump field and a
 * byte-budgeted LRU of rendered pages. Pure Kotlin, so a plain JVM test runs it; the screen (PdfView.kt) only draws.
 */
object PdfZoom {
    const val MIN = 1f
    const val MAX = 4f
    /** Pixels of one rendered page, at most: a zoomed A4 page at 4 times the screen width would otherwise be a 90 MB bitmap. */
    const val MAX_PIXELS_PER_PAGE = 8_000_000L
    /** Widths are rounded UP to a multiple of this, so a pinch re-renders a page only when it crosses a step. */
    const val WIDTH_STEP = 256

    fun clamp(z: Float): Float = if (z.isNaN()) MIN else z.coerceIn(MIN, MAX)

    /** Tap twice: zoomed in goes back to the page width, otherwise to 2.5x. */
    fun doubleTap(current: Float): Float = if (current > 1.05f) MIN else 2.5f

    /**
     * The pixel width to render a page at for a viewport [viewportPx] wide at [zoom]. [ratio] is height / width of the page; the result
     * keeps width * height under [MAX_PIXELS_PER_PAGE]. Never below 1.
     */
    fun renderWidth(viewportPx: Int, zoom: Float, ratio: Float = 1.42f): Int {
        val wanted = (viewportPx * clamp(zoom)).toInt().coerceAtLeast(1)
        val stepped = ((wanted + WIDTH_STEP - 1) / WIDTH_STEP) * WIDTH_STEP
        val r = if (ratio.isNaN() || ratio < 0.05f) 1.42f else ratio
        // w * (w * r) <= cap  =>  w <= sqrt(cap / r); the root by a few Newton steps (no kotlin.math needed)
        var w = stepped.toDouble()
        val cap = MAX_PIXELS_PER_PAGE / r.toDouble()
        if (w * w > cap) {
            var x = w
            repeat(20) { x = (x + cap / x) / 2 }
            w = x
        }
        return w.toInt().coerceAtLeast(1)
    }
}

/** The "go to page" field: what a person typed against the number of pages. Pages count from 1 on screen, from 0 here. */
object PageJump {
    /** The 0-based index to scroll to, or null when the text is not a page of this document. */
    fun parse(text: String, pageCount: Int): Int? {
        val n = text.trim().toIntOrNull() ?: return null
        return if (n in 1..pageCount) n - 1 else null
    }

    /** The page to show in the indicator: the first visible one, kept inside the document. */
    fun current(firstVisible: Int, pageCount: Int): Int = if (pageCount <= 0) 0 else firstVisible.coerceIn(0, pageCount - 1) + 1
}

/** Search inside a PDF: the hits are the pages of the matches in reading order; next and previous wrap around. */
object PdfSearch {
    const val MAX_HITS = 500
    /** A query shorter than this is not run (one letter matches half the document). */
    const val MIN_QUERY = 2

    fun runnable(query: String): Boolean = query.trim().length >= MIN_QUERY

    /** The hit after [at] (-1 = none shown yet) in the direction asked; -1 when there are no hits. */
    fun step(count: Int, at: Int, forward: Boolean): Int = when {
        count <= 0 -> -1
        at < 0 -> if (forward) 0 else count - 1
        forward -> (at + 1) % count
        else -> (at - 1 + count) % count
    }
}

/** A page at a width: the unit the cache keeps. */
data class PageKey(val page: Int, val width: Int)

/**
 * Least-recently-used cache with a BYTE budget (a bitmap is its pixels, not one slot). [sizeOf] gives the bytes of a value. An
 * evicted value is only forgotten, never freed: the screen may still be drawing it (the garbage collector does the rest).
 * Not thread safe: used from the composition thread only.
 */
class PageCache<V>(val budgetBytes: Long, private val sizeOf: (V) -> Long) {
    private val map = LinkedHashMap<PageKey, V>()
    var usedBytes: Long = 0
        private set

    val size: Int get() = map.size

    fun get(key: PageKey): V? {
        val v = map.remove(key) ?: return null
        map[key] = v // the most recent goes last
        return v
    }

    fun put(key: PageKey, value: V) {
        map.remove(key)?.let { usedBytes -= sizeOf(it) }
        val b = sizeOf(value)
        if (b > budgetBytes) return // bigger than the whole budget: not kept (it would evict everything for one page)
        map[key] = value
        usedBytes += b
        while (usedBytes > budgetBytes) {
            val oldest = map.keys.first()
            usedBytes -= sizeOf(map.remove(oldest)!!)
        }
    }

    /**
     * Any picture of [page] to show while the right one renders: the one closest to [width] (a blurry page beats an empty one).
     * Does not change the order.
     */
    fun nearest(page: Int, width: Int): V? =
        map.entries.filter { it.key.page == page }.minByOrNull { kotlin.math.abs(it.key.width - width) }?.value

    fun clear() { map.clear(); usedBytes = 0 }
}

/** Why a PDF could not be drawn. The screen then shows the details card (share, open with), never a bare error. */
enum class PdfFailure { DAMAGED, PASSWORD, NO_PAGES }

sealed interface PdfOpenResult {
    data class Opened(val doc: PdfDocument) : PdfOpenResult
    data class Failed(val reason: PdfFailure) : PdfOpenResult
}

/** Opens [path] and turns a document with no pages into a failure (the engine may return one that opens but is empty). */
fun PdfEngine.openChecked(path: String): PdfOpenResult = when (val r = open(path)) {
    is PdfOpenResult.Failed -> r
    is PdfOpenResult.Opened -> if (r.doc.pageCount <= 0) { r.doc.close(); PdfOpenResult.Failed(PdfFailure.NO_PAGES) } else r
}

/** Whether [path] can be drawn: opens it, checks it has pages, closes it. The answer that sends a bad PDF to the details card. */
fun PdfEngine.canDraw(path: String): Boolean = when (val r = openChecked(path)) {
    is PdfOpenResult.Opened -> { r.doc.close(); true }
    is PdfOpenResult.Failed -> false
}
