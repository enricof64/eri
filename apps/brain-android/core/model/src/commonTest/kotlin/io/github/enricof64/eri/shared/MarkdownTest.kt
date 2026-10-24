package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseMarkdown
import kotlin.test.Test
import kotlin.test.assertEquals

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
}
