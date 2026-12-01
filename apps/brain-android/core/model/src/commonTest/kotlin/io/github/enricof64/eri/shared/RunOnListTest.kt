// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.RunOnList
import io.github.enricof64.eri.shared.text.parseChatMarkdown
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §312.5: the web's vectors (mem0-dashboard/tests/markdown.test.mjs). Fictional data. */
class RunOnListTest {
    @Test
    fun aRunOnNumberedListBecomesAList() {
        val run = "1. The Lantern Keeper — Hale, 2015 2. Harbor Lights — Marsh, 2018 3. Slow Rivers — Quill, 2016"
        val blocks = parseChatMarkdown(run)
        assertEquals(listOf("The Lantern Keeper — Hale, 2015", "Harbor Lights — Marsh, 2018", "Slow Rivers — Quill, 2016"),
            blocks.map { (it as MdBlock.Bullet).text })
        assertTrue(blocks.all { (it as MdBlock.Bullet).ordered != null })
    }

    @Test
    fun aLeadInStaysAParagraph() {
        val blocks = parseChatMarkdown("Found 3 books: 1. A book 2. B book 3. C book")
        assertEquals("Found 3 books:", (blocks[0] as MdBlock.Para).text)
        assertEquals(listOf("A book", "B book", "C book"), blocks.drop(1).map { (it as MdBlock.Bullet).text })
    }

    @Test
    fun linesThatAreAlreadyAListStayAsTheyWere() {
        val blocks = parseChatMarkdown("Found:\n1. A\n2. B\n3. C")
        assertEquals(listOf("A", "B", "C"), blocks.filterIsInstance<MdBlock.Bullet>().map { it.text })
    }

    @Test
    fun falsePositivesStayText() {
        assertNull(RunOnList.split("Only two: 1. A thing 2. B thing here"))
        assertNull(RunOnList.split("In 2015 2. then 3. maybe 4. no"))
        assertNull(RunOnList.split("`code` 1. a 2. b 3. c is left alone here"))
        assertNull(RunOnList.split("see [x](http://e.org) 1. a 2. b 3. c tail"))
        assertEquals("```\n1. a 2. b 3. c is code here ok\n```", RunOnList.repair("```\n1. a 2. b 3. c is code here ok\n```"))
    }
}
