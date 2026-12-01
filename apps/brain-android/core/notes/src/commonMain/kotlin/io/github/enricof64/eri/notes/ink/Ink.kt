// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ink

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlin.math.hypot
import kotlin.math.roundToInt

/**
 * A drawing block of a note (SPEC §24.7), as ERI Note edits it: strokes on a
 * sheet [width] units wide (1000, whatever the screen: a drawing made on the
 * cover screen looks the same unfolded) and [height] units tall. Saved as the
 * `.ink.json` sidecar next to the PNG that every other Notes client shows.
 *
 * Format `eri-ink` v1:
 * ```
 * {"format":"eri-ink","version":1,"width":1000,"height":700,"background":"#FFFFFFFF",
 *  "strokes":[{"tool":"pen","color":"#FF1C1C1E","size":4.0,"points":[x,y,p, x,y,p, …]}]}
 * ```
 * `points` are (x, y, pressure 0..1) triplets in sheet units; unknown fields are
 * ignored on read, so a later version can add some without breaking v1 apps.
 */
@Serializable
data class InkDoc(
    val format: String = FORMAT,
    val version: Int = 1,
    val width: Int = WIDTH,
    val height: Int = DEFAULT_HEIGHT,
    val background: String = PAPER,
    val strokes: List<InkStroke> = emptyList(),
) {
    fun toJson(): String = json.encodeToString(serializer(), this)

    companion object {
        const val FORMAT = "eri-ink"
        const val WIDTH = 1000
        const val DEFAULT_HEIGHT = 700
        const val MAX_HEIGHT = 6000
        /** The sheet is paper-white in both themes: the PNG looks the same in every client. */
        const val PAPER = "#FFFFFFFF"

        private val json = Json { encodeDefaults = true; ignoreUnknownKeys = true }

        /** null = not an `eri-ink` document this app can read. */
        fun parse(text: String): InkDoc? {
            val d = runCatching { json.decodeFromString(serializer(), text) }.getOrNull() ?: return null
            if (d.format != FORMAT || d.version < 1 || d.width <= 0 || d.height <= 0) return null
            return d.copy(strokes = d.strokes.filter { it.points.size >= 3 && it.points.size % 3 == 0 })
        }
    }
}

@Serializable
data class InkStroke(
    /** [InkTool.id]: `pen` or `highlighter`. */
    val tool: String = InkTool.PEN.id,
    /** `#AARRGGBB`. */
    val color: String,
    /** Base width in sheet units (the pen varies it with pressure). */
    val size: Float,
    /** x, y, pressure triplets. */
    val points: List<Float>,
) {
    val count: Int get() = points.size / 3
    fun x(i: Int) = points[i * 3]
    fun y(i: Int) = points[i * 3 + 1]
    fun p(i: Int) = points[i * 3 + 2]
    val inkTool: InkTool get() = InkTool.of(tool)

    /** Width at point [i] in sheet units. */
    fun width(i: Int): Float = when (inkTool) {
        InkTool.HIGHLIGHTER -> size
        else -> size * (0.35f + 0.9f * p(i).coerceIn(0f, 1f))
    }
}

enum class InkTool(val id: String) {
    PEN("pen"), HIGHLIGHTER("highlighter"), ERASER("eraser");

    companion object {
        fun of(id: String) = entries.firstOrNull { it.id == id && it != ERASER } ?: PEN
    }
}

/** The palette (on paper-white): ink colors and the highlighter's. `#AARRGGBB`. */
object InkPalette {
    val pen = listOf("#FF1C1C1E", "#FF2F6FED", "#FFE5484D", "#FF2E9E5B", "#FFF59E0B", "#FF8E5BD9")
    val highlighter = listOf("#FFFFD60A", "#FF7EE787", "#FF79C0FF", "#FFFF9BCE")
    /** Base widths (sheet units) of the three sizes, per tool. */
    val penSizes = listOf(2.5f, 4.5f, 8f)
    val highlighterSizes = listOf(14f, 22f, 34f)
    const val HIGHLIGHTER_ALPHA = 0.38f

    /** `#AARRGGBB` / `#RRGGBB` → ARGB; null when unreadable. */
    fun argb(hex: String): Int? {
        val h = hex.removePrefix("#")
        val v = h.toLongOrNull(16) ?: return null
        return when (h.length) {
            8 -> v.toInt()
            6 -> (0xFF000000L or v).toInt()
            else -> null
        }
    }
}

/**
 * The drawing being edited: strokes, the sheet's height, undo / redo. Pure
 * (no Android, no Compose): the editor screen draws what it says.
 */
class InkEditor(doc: InkDoc) {
    private val background = doc.background
    val width = doc.width
    var height = doc.height
        private set
    var strokes: List<InkStroke> = doc.strokes
        private set

    /** One undo step: the sheet before and after it (lists are shared, not copied stroke by stroke). */
    private data class Step(val before: List<InkStroke>, val after: List<InkStroke>, val hBefore: Int, val hAfter: Int)

    private val undos = ArrayDeque<Step>()
    private val redos = ArrayDeque<Step>()
    private var eraseStart: List<InkStroke>? = null

    /** Something changed since it was opened (or since [markSaved]). */
    var changed = false
        private set

    val canUndo get() = undos.isNotEmpty()
    val canRedo get() = redos.isNotEmpty()

    fun doc() = InkDoc(width = width, height = height, background = background, strokes = strokes)

    fun markSaved() { changed = false }

    /** A finished stroke (rounded: x/y to 0.1 unit, pressure to 0.01, like the JSON keeps them). */
    fun add(stroke: InkStroke) {
        if (stroke.count < 1) return
        val s = stroke.copy(points = stroke.points.mapIndexed { i, v ->
            if (i % 3 == 2) (v.coerceIn(0f, 1f) * 100).roundToInt() / 100f else (v * 10).roundToInt() / 10f
        })
        commit(strokes, strokes + s, height, height)
    }

    /** One eraser drag = one undo step: [beginErase], [eraseAt]…, [endErase]. */
    fun beginErase() { eraseStart = strokes }

    /** Removes the strokes within [radius] of (x, y); true when something went. */
    fun eraseAt(x: Float, y: Float, radius: Float): Boolean {
        if (eraseStart == null) eraseStart = strokes
        val next = strokes.filterNot { hits(it, x, y, radius) }
        if (next.size == strokes.size) return false
        strokes = next
        changed = true
        return true
    }

    fun endErase() {
        val before = eraseStart ?: return
        eraseStart = null
        if (before.size != strokes.size) commit(before, strokes, height, height)
    }

    /**
     * A new, empty sheet takes the shape of the screen it is drawn on (a tall
     * sheet on the cover screen, a wider one unfolded). No undo step; false once
     * something is drawn (a drawing never changes shape by itself).
     */
    fun fitHeight(to: Int): Boolean {
        if (strokes.isNotEmpty() || undos.isNotEmpty()) return false
        val h = to.coerceIn(MIN_FIT, InkDoc.MAX_HEIGHT)
        if (h == height) return false
        height = h
        return true
    }

    /** More room below (half a sheet), up to [InkDoc.MAX_HEIGHT]. */
    fun grow(by: Int = InkDoc.DEFAULT_HEIGHT / 2): Boolean {
        val to = (height + by).coerceAtMost(InkDoc.MAX_HEIGHT)
        if (to == height) return false
        commit(strokes, strokes, height, to)
        return true
    }

    fun undo() {
        val st = undos.removeLastOrNull() ?: return
        strokes = st.before
        height = st.hBefore
        redos.addLast(st)
        changed = true
    }

    fun redo() {
        val st = redos.removeLastOrNull() ?: return
        strokes = st.after
        height = st.hAfter
        undos.addLast(st)
        changed = true
    }

    private fun commit(before: List<InkStroke>, after: List<InkStroke>, hBefore: Int, hAfter: Int) {
        strokes = after
        height = hAfter
        undos.addLast(Step(before, after, hBefore, hAfter))
        if (undos.size > MAX_UNDO) undos.removeFirst()
        redos.clear()
        changed = true
    }

    companion object {
        const val MAX_UNDO = 200
        /** The flattest a new sheet gets (a wide, short screen). */
        const val MIN_FIT = 450

        /** Does (x, y) with [radius] touch stroke [s]? (distance to its polyline ≤ radius + half its width) */
        fun hits(s: InkStroke, x: Float, y: Float, radius: Float): Boolean {
            if (s.count == 1) return hypot(s.x(0) - x, s.y(0) - y) <= radius + s.width(0) / 2
            for (i in 1 until s.count) {
                val d = segmentDistance(x, y, s.x(i - 1), s.y(i - 1), s.x(i), s.y(i))
                if (d <= radius + s.width(i) / 2) return true
            }
            return false
        }

        fun segmentDistance(px: Float, py: Float, ax: Float, ay: Float, bx: Float, by: Float): Float {
            val dx = bx - ax
            val dy = by - ay
            val len2 = dx * dx + dy * dy
            val t = if (len2 == 0f) 0f else (((px - ax) * dx + (py - ay) * dy) / len2).coerceIn(0f, 1f)
            return hypot(px - (ax + t * dx), py - (ay + t * dy))
        }
    }
}

/** What a pointer does on the sheet. */
enum class InkAction { DRAW, ERASE, IGNORE }

enum class PointerKind { TOUCH, STYLUS, ERASER, MOUSE }

/**
 * Palm rejection and the S Pen: a stylus draws (its side button or its eraser
 * end erase); once a stylus has been seen, a finger or a palm on the screen no
 * longer inks ([fingerDraws] false), unless the user turns finger drawing back on.
 * Without a stylus the finger draws.
 */
class InkInputPolicy(stylusKnown: Boolean) {
    var stylusSeen = stylusKnown
        private set
    var fingerDraws = !stylusKnown

    /** True the first time a stylus shows up (the screen remembers it, and stops finger ink). */
    fun action(kind: PointerKind, stylusButton: Boolean, tool: InkTool): Pair<InkAction, Boolean> {
        var firstStylus = false
        val a = when (kind) {
            PointerKind.ERASER -> InkAction.ERASE
            PointerKind.STYLUS -> {
                if (!stylusSeen) { stylusSeen = true; fingerDraws = false; firstStylus = true }
                if (stylusButton || tool == InkTool.ERASER) InkAction.ERASE else InkAction.DRAW
            }
            PointerKind.MOUSE -> if (tool == InkTool.ERASER) InkAction.ERASE else InkAction.DRAW
            PointerKind.TOUCH -> when {
                !fingerDraws -> InkAction.IGNORE
                tool == InkTool.ERASER -> InkAction.ERASE
                else -> InkAction.DRAW
            }
        }
        return a to firstStylus
    }

    companion object {
        /** A finger's or a mouse's "pressure" is not a pen's: a steady middle value. */
        const val FLAT_PRESSURE = 0.5f
    }
}

/** Drawings in a note's Markdown: `![drawing](.attachments.<id>/drawing-<16 hex>.png)`. */
object InkPaths {
    private val drawing = Regex("""(^|/)drawing-([0-9a-f]{16})\.png$""")

    fun isDrawing(path: String): Boolean = drawing.containsMatchIn(path)

    /** The drawing's id (its 16 hex), null for any other image. */
    fun id(path: String): String? = drawing.find(path)?.groupValues?.get(2)
}
