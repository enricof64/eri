// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.text.Crumb
import io.github.enricof64.eri.shared.text.MdOutline
import io.github.enricof64.eri.shared.text.collapseCrumbs
import io.github.enricof64.eri.shared.text.neighboursOf
import io.github.enricof64.eri.shared.text.parseWikiMarkdown
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MdSectionsTest {
    private val md = "Intro line\n\n# One\ntext\n\n## Two `x`\ntext\n\n#### Deep\ndeep\n\n```\n# not a heading\n```\n\n### Three\nz"

    @Test fun sectionsStartAtHeadingsUpToLevelThree() {
        val s = MdOutline.sections(parseWikiMarkdown(md))
        assertEquals(listOf(null, "One", "Two `x`", "Three"), s.map { it.heading?.text })
        // the level-4 heading and the code block stay inside the section they belong to
        assertEquals(4, s[2].blocks.size)
        val items = MdOutline.items(s)
        assertEquals(listOf("One", "Two x", "Three"), items.map { it.title })
        assertEquals(listOf(1, 2, 3), items.map { it.level })
        assertEquals(listOf(1, 2, 3), items.map { it.section })
        assertTrue(MdOutline.worthShowing(items))
        assertFalse(MdOutline.worthShowing(items.take(2)))
    }

    @Test fun neighboursAndCollapsedCrumbs() {
        val l = listOf("a", "b", "c")
        assertEquals(null to "b", neighboursOf(l) { it == "a" }.let { it.previous to it.next })
        assertEquals("a" to "c", neighboursOf(l) { it == "b" }.let { it.previous to it.next })
        assertNull(neighboursOf(l) { it == "zz" }.previous)
        assertEquals(listOf("a", "b").mapIndexed { i, s -> Crumb(s, i) }, collapseCrumbs(listOf("a", "b")))
        val c = collapseCrumbs(listOf("Home", "Cars", "Kia", "Manual", "Chapter 2", "Overview"), 4)
        assertEquals(listOf("Home", "…", "Chapter 2", "Overview"), c.map { it.label })
        assertEquals(listOf(0, null, 4, 5), c.map { it.index })
    }
}
