package io.github.enricof64.eri.car

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class CarChatLogTest {
    @Test fun keepsOnlyTheLastMessages() {
        val log = CarChatLog(max = 3)
        log.eri("ciao", 1)
        log.user("che tempo fa", 2)
        log.eri("sole", 3)
        log.user("e domani", 4)
        assertEquals(listOf("che tempo fa", "sole", "e domani"), log.messages.map { it.text })
        assertFalse(log.endsWithEri)
        log.eri("pioggia", 5)
        assertTrue(log.endsWithEri)
        assertEquals(3, log.messages.size)
    }

    @Test fun emptyTextIsIgnored() {
        val log = CarChatLog()
        log.user("   ", 1)
        assertTrue(log.messages.isEmpty())
    }

    @Test fun cleanRemovesMarkdownAndShortens() {
        assertEquals("Domani piove a Lione", CarChatLog.clean("**Domani** piove a\n\n_Lione_"))
        assertEquals("vedi Meteo", CarChatLog.clean("vedi [Meteo](https://example.org)"))
        assertEquals("prima dopo", CarChatLog.clean("prima ```kotlin\nval x = 1\n``` dopo"))
        val long = CarChatLog.clean("a".repeat(2000))
        assertEquals(CarChatLog.MAX_CHARS, long.length)
        assertTrue(long.endsWith("…"))
    }
}
