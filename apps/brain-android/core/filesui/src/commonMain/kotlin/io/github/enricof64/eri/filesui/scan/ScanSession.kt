// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

/**
 * One page of a scan being edited. [file] is a plain file name in the session folder (the photo is never changed: crop, turn and
 * filter are only remembered), [quad] is the crop in the picture AFTER [quarterTurns] clockwise quarter turns were applied to it.
 */
data class ScanPage(
    val file: String,
    val quad: Quad,
    val quarterTurns: Int = 0,
    val filter: ScanFilter = ScanFilter.ENHANCED,
    /** The engine was not sure of the crop (implausible shape, nothing found): the editor asks the person to look at the corners. */
    val needsCheck: Boolean = false,
) {
    fun turnedCw(): ScanPage = copy(quad = quad.rotatedCw(), quarterTurns = (quarterTurns + 1) % 4)
}

/** The pages of the scan in order, with the edits as pure list operations; [encode] / [decode] keep them across a process death. */
data class ScanSession(val pages: List<ScanPage> = emptyList()) {
    fun add(p: ScanPage) = copy(pages = pages + p)
    fun replace(i: Int, p: ScanPage) = if (i in pages.indices) copy(pages = pages.toMutableList().also { it[i] = p }) else this
    fun remove(i: Int) = if (i in pages.indices) copy(pages = pages.filterIndexed { j, _ -> j != i }) else this

    /** Moves page [i] by [delta] places (clamped to the ends). */
    fun move(i: Int, delta: Int): ScanSession {
        if (i !in pages.indices) return this
        val j = (i + delta).coerceIn(0, pages.lastIndex)
        if (j == i) return this
        val l = pages.toMutableList()
        val p = l.removeAt(i); l.add(j, p)
        return copy(pages = l)
    }

    fun encode(): String = buildString {
        append("eri-scan 1\n")
        for (p in pages) {
            append(p.file).append('|')
            append(p.quad.points.joinToString(",") { "${it.x},${it.y}" }).append('|')
            append(p.quarterTurns).append('|').append(p.filter.name)
            if (p.needsCheck) append("|check")   // a fifth field only when set: a four-field line stays what it always was
            append('\n')
        }
    }

    companion object {
        /** Reads what [encode] wrote; a damaged line is skipped, a damaged header gives an empty session. */
        fun decode(text: String): ScanSession {
            val lines = text.lines()
            if (lines.firstOrNull()?.trim() != "eri-scan 1") return ScanSession()
            val pages = lines.drop(1).mapNotNull { line ->
                val f = line.split('|')
                if ((f.size != 4 && f.size != 5) || f[0].isBlank() || '/' in f[0] || f[0].contains("..")) return@mapNotNull null
                val n = f[1].split(',').mapNotNull { it.toDoubleOrNull() }
                if (n.size != 8) return@mapNotNull null
                val q = Quad(Pt(n[0], n[1]), Pt(n[2], n[3]), Pt(n[4], n[5]), Pt(n[6], n[7])).clamped()
                val t = f[2].toIntOrNull() ?: return@mapNotNull null
                val flt = ScanFilter.entries.firstOrNull { it.name == f[3] } ?: return@mapNotNull null
                ScanPage(f[0], q, ((t % 4) + 4) % 4, flt, needsCheck = f.getOrNull(4) == "check")
            }
            return ScanSession(pages)
        }
    }
}
