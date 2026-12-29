// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.math.max
import kotlin.math.min

/** What a page looks like in the PDF. */
/** [AUTO] was added last: the saved state stores the entry names, so the older ones keep working. */
enum class ScanFilter { ORIGINAL, ENHANCED, GRAYSCALE, BLACK_WHITE, AUTO }

object ScanFilters {
    fun apply(img: PixelImage, filter: ScanFilter): PixelImage = when (filter) {
        ScanFilter.ORIGINAL -> img
        ScanFilter.ENHANCED -> enhanced(img)
        ScanFilter.GRAYSCALE -> grayscale(img)
        ScanFilter.BLACK_WHITE -> blackWhite(img)
        ScanFilter.AUTO -> apply(img, autoChoice(img))
    }

    /**
     * "Auto": a page with a lot of ink (a filled form, a dense paragraph) earns the small, crisp black and white; anything sparse, or
     * without a clean split between ink and paper, keeps the colour-preserving Document look. Judged on a sample of the luminance
     * histogram: the split sits half way between its 10th and 90th percentile, and at least 20% of the pixels must be darker.
     */
    fun autoChoice(img: PixelImage): ScanFilter {
        val stride = max(1, img.argb.size / 4096)
        val samples = ArrayList<Int>(4096)
        var i = 0
        while (i < img.argb.size) { samples.add(luma(img.argb[i])); i += stride }
        samples.sort()
        val p10 = samples[(samples.size * 0.10).toInt().coerceIn(0, samples.size - 1)]
        val p90 = samples[(samples.size * 0.90).toInt().coerceIn(0, samples.size - 1)]
        if (p90 - p10 < 24) return ScanFilter.ENHANCED
        val split = p10 + (p90 - p10) / 2
        return if (samples.count { it < split } >= samples.size * 0.20) ScanFilter.BLACK_WHITE else ScanFilter.ENHANCED
    }

    /**
     * "Document" look: the paper colour is estimated locally (block maximum, blurred: ink is thinner than a block so it
     * vanishes), every pixel is divided by it so the paper becomes white whatever the light, then the contrast is stretched.
     */
    fun enhanced(img: PixelImage): PixelImage {
        val bg = background(img)
        val out = IntArray(img.argb.size)
        for (i in out.indices) {
            val p = img.argb[i]
            val s = 255.0 / max(bg[i], 40)
            out[i] = (0xFF shl 24) or (lv(((p shr 16) and 0xFF) * s) shl 16) or (lv(((p shr 8) and 0xFF) * s) shl 8) or lv((p and 0xFF) * s)
        }
        return PixelImage(img.width, img.height, out)
    }

    fun grayscale(img: PixelImage): PixelImage {
        val g = flatGray(img)
        return PixelImage(img.width, img.height, IntArray(g.size) { val v = g[it]; (0xFF shl 24) or (v shl 16) or (v shl 8) or v })
    }

    /** Pure black ink on white paper: the flattened grey cut at a threshold found from its own histogram (Otsu), so uneven light does not matter. */
    fun blackWhite(img: PixelImage): PixelImage {
        val g = flatGray(img)
        val t = otsu(g).coerceIn(110, 200)
        return PixelImage(img.width, img.height, IntArray(g.size) { if (g[it] < t) 0xFF000000.toInt() else 0xFFFFFFFF.toInt() })
    }

    internal fun lv(v: Double): Int {
        // levels: below 15% of white is ink, above 95% is paper
        val r = (v - 38.0) * 255.0 / (242.0 - 38.0)
        return r.toInt().coerceIn(0, 255)
    }

    private fun flatGray(img: PixelImage): IntArray {
        val bg = background(img)
        return IntArray(img.argb.size) { lv(luma(img.argb[it]) * 255.0 / max(bg[it], 40)) }
    }

    /** Local paper brightness per pixel (luma), from block maxima blurred and bilinearly enlarged. */
    internal fun background(img: PixelImage): IntArray {
        val w = img.width; val h = img.height
        val b = max(4, max(w, h) / 120)
        val bw = (w + b - 1) / b; val bh = (h + b - 1) / b
        var m = IntArray(bw * bh)
        for (by in 0 until bh) for (bx in 0 until bw) {
            var mx = 0
            for (y in by * b until min(h, (by + 1) * b)) for (x in bx * b until min(w, (bx + 1) * b)) mx = max(mx, luma(img.argb[y * w + x]))
            m[by * bw + bx] = mx
        }
        m = SobelDocumentDetector.boxBlur(SobelDocumentDetector.boxBlur(m, bw, bh, 2), bw, bh, 2)
        val out = IntArray(w * h)
        for (y in 0 until h) {
            val fy = ((y + 0.5) / b - 0.5).coerceIn(0.0, (bh - 1).toDouble()); val y0 = fy.toInt(); val y1 = min(bh - 1, y0 + 1); val ty = fy - y0
            for (x in 0 until w) {
                val fx = ((x + 0.5) / b - 0.5).coerceIn(0.0, (bw - 1).toDouble()); val x0 = fx.toInt(); val x1 = min(bw - 1, x0 + 1); val tx = fx - x0
                val top = m[y0 * bw + x0] + (m[y0 * bw + x1] - m[y0 * bw + x0]) * tx
                val bot = m[y1 * bw + x0] + (m[y1 * bw + x1] - m[y1 * bw + x0]) * tx
                out[y * w + x] = (top + (bot - top) * ty).toInt()
            }
        }
        return out
    }

    internal fun otsu(g: IntArray): Int {
        val hist = IntArray(256)
        for (v in g) hist[v]++
        val total = g.size.toDouble()
        var sum = 0.0
        for (i in 0 until 256) sum += i * hist[i]
        var wB = 0.0; var sB = 0.0; var best = -1.0; var t = 128
        for (i in 0 until 256) {
            wB += hist[i]
            if (wB == 0.0) continue
            val wF = total - wB
            if (wF == 0.0) break
            sB += i * hist[i]
            val mB = sB / wB; val mF = (sum - sB) / wF
            val v = wB * wF * (mB - mF) * (mB - mF)
            if (v > best) { best = v; t = i }
        }
        return t
    }

    /** Turns a picture by [quarterTurns] x 90 degrees clockwise. */
    fun rotate(img: PixelImage, quarterTurns: Int): PixelImage {
        val k = ((quarterTurns % 4) + 4) % 4
        if (k == 0) return img
        val w = img.width; val h = img.height
        val ow = if (k == 2) w else h; val oh = if (k == 2) h else w
        val out = IntArray(w * h)
        for (y in 0 until h) for (x in 0 until w) {
            val (nx, ny) = when (k) { 1 -> (h - 1 - y) to x; 2 -> (w - 1 - x) to (h - 1 - y); else -> y to (w - 1 - x) }
            out[ny * ow + nx] = img.argb[y * w + x]
        }
        return PixelImage(ow, oh, out)
    }
}
