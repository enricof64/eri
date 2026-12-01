// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseMarkdown
import io.github.enricof64.eri.shared.text.parseChatMarkdown
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class MarkdownTest {
    @Test fun blocksFromSiyuanExport() {
        val md = """
            # Olio motore

            *Manutenzione · pagina 480*
            continua qui
            {: id="20260101000000-abc"}

            - primo
              - annidato
            2. secondo
            > nota
            ```
            codice
            ```
            | A | B |
            |---|---|
            | 1 | 2 |
            ---
        """.trimIndent()
        val b = parseMarkdown(md)
        assertEquals(MdBlock.Heading(1, "Olio motore"), b[0])
        assertEquals(MdBlock.Para("*Manutenzione · pagina 480* continua qui"), b[1])
        assertEquals(MdBlock.Bullet("primo"), b[2])
        assertEquals(MdBlock.Bullet("annidato", depth = 1), b[3])
        assertEquals(MdBlock.Bullet("secondo", "2."), b[4])
        assertEquals(MdBlock.Quote("nota"), b[5])
        assertEquals(MdBlock.Code("codice"), b[6])
        assertEquals(MdBlock.Code("| A | B |\n| 1 | 2 |"), b[7])
        assertEquals(MdBlock.Rule, b[8])
        assertEquals(9, b.size)
    }

    @Test fun ticketBodyParsesHeadingsListsTableAndCode() {
        val md = """
            # Title

            ## What happens
            - **one**
            - two `code`

            | A | B |
            |---|---|
            | 1 | 2 |

            ```kotlin
            val x = 1
            ```
        """.trimIndent()
        val blocks = parseChatMarkdown(md)

        // Check for heading level 1
        assertTrue(blocks.any { it is MdBlock.Heading && it.level == 1 && it.text == "Title" }, "Should have level 1 heading")

        // Check for heading level 2
        assertTrue(blocks.any { it is MdBlock.Heading && it.level == 2 && it.text == "What happens" }, "Should have level 2 heading")

        // Check for bullet items
        assertTrue(blocks.any { it is MdBlock.Bullet && it.text.contains("one") }, "Should have bullet with 'one'")
        assertTrue(blocks.any { it is MdBlock.Bullet && it.text.contains("two") }, "Should have bullet with 'two'")

        // Check for table
        assertTrue(blocks.any { it is MdBlock.Table && it.header.size == 2 && it.rows.size == 1 }, "Should have table with 2 columns and 1 row")

        // Check for code block
        assertTrue(blocks.any { it is MdBlock.Code && it.lang == "kotlin" && it.text.contains("val x = 1") }, "Should have kotlin code block")
    }

    @Test fun rawHtmlStaysText() {
        val md = "<b>hi</b> <script>x</script>"
        val blocks = parseChatMarkdown(md)

        // Should have a single paragraph
        assertEquals(1, blocks.size, "Should have single block")
        val block = blocks[0]
        assertTrue(block is MdBlock.Para, "Block should be a paragraph")

        // Raw HTML should stay as text
        assertTrue((block as MdBlock.Para).text.contains("<script>"), "Raw HTML should remain in text")
    }
}
