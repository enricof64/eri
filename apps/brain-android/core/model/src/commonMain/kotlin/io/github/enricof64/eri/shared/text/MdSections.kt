// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.text

/** One stretch of a page: the blocks from a heading (level 1-3) up to the next one. The first section may have no heading. */
data class MdSection(val heading: MdBlock.Heading?, val blocks: List<MdBlock>)

/** An entry of a page's table of contents; [section] is the index in [MdOutline.sections]. */
data class OutlineItem(val level: Int, val title: String, val section: Int)

/** The sections and the outline of a page: what the compact «On this page» list and the scroll-to-heading use. */
object MdOutline {
    /** Headings up to this level start a new section (and are listed in the outline). */
    const val MAX_LEVEL = 3

    fun sections(blocks: List<MdBlock>): List<MdSection> {
        val out = ArrayList<MdSection>()
        var head: MdBlock.Heading? = null
        var cur = ArrayList<MdBlock>()
        for (b in blocks) {
            if (b is MdBlock.Heading && b.level <= MAX_LEVEL) {
                if (head != null || cur.isNotEmpty()) out += MdSection(head, cur)
                head = b; cur = ArrayList()
            } else cur += b
        }
        if (head != null || cur.isNotEmpty()) out += MdSection(head, cur)
        return out
    }

    fun items(sections: List<MdSection>): List<OutlineItem> = sections.mapIndexedNotNull { i, s ->
        s.heading?.let { OutlineItem(it.level, InlineMarkdown.plain(it.text), i) }
    }

    /** Worth showing: three headings or more. */
    fun worthShowing(items: List<OutlineItem>): Boolean = items.size >= 3
}

/** The neighbours of an item in a list (docs sites' «previous / next»). */
data class Neighbours<T>(val previous: T?, val next: T?)

fun <T> neighboursOf(items: List<T>, match: (T) -> Boolean): Neighbours<T> {
    val i = items.indexOfFirst(match)
    if (i < 0) return Neighbours(null, null)
    return Neighbours(items.getOrNull(i - 1), items.getOrNull(i + 1))
}

/**
 * The breadcrumb of a deep path with a long middle shortened: the first item, an ellipsis and the last [tail] items. Always
 * ends with the current item. [Crumb.index] is the position in the full path (null for the ellipsis).
 */
data class Crumb(val label: String, val index: Int?)

fun collapseCrumbs(labels: List<String>, maxVisible: Int = 4): List<Crumb> {
    val all = labels.mapIndexed { i, l -> Crumb(l, i) }
    if (all.size <= maxVisible || maxVisible < 3) return all
    val tail = maxVisible - 2
    return listOf(all.first(), Crumb("…", null)) + all.takeLast(tail)
}
