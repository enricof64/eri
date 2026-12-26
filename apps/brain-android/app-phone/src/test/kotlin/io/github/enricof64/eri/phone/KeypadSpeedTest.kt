// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.DialPlan
import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.phone.domain.Recents
import io.github.enricof64.eri.phone.domain.T9
import io.github.enricof64.eri.phone.ui.Paste
import io.github.enricof64.eri.phone.ui.pairGroup
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class KeypadSpeedTest {
    private val names = listOf("Alice", "Bob", "Élodie", "Chloé", "Mario", "Maria", "Zoë", "François", "Ngozi", "Søren")
    private val book = (0 until 3000).map { i ->
        PhoneContact(i.toLong(), "${names[i % names.size]} ${names[(i / 7) % names.size]}-$i", listOf("+1 555 01${i % 100} ${1000 + i}"))
    }

    /**
     * The owner's «digitare è super lento» (09/11): the old search folded every character
     * with Normalizer + Regex at every key press, on the main thread. Now the index is built
     * once and a key press is string compares, off the main thread.
     *
     * A hard millisecond budget flaked on shared CI runners (a noisy neighbour stalls one run
     * for tens of milliseconds). So the test measures the BEST of several rounds (a stall
     * cannot lower a minimum) and checks what the design promises, a RELATIVE fact: a key
     * press on the prebuilt index is faster than the same search that rebuilds the index each
     * time. The absolute bound is only a far-away sanity ceiling, not the assertion that matters.
     */
    @Test fun aKeyPressSearchIsFast() {
        val ix = T9.index(book)
        val keys = "62742"
        fun round(block: (String) -> Unit): Double {
            val t0 = System.nanoTime()
            for (k in 1..keys.length) block(keys.take(k))
            return (System.nanoTime() - t0) / 1e6 / keys.length
        }
        repeat(3) { round { T9.search(it, ix); T9.search(it, book) } } // warm-up (JIT)
        val indexed = (1..9).minOf { round { T9.search(it, ix) } }
        val rebuilt = (1..9).minOf { round { T9.search(it, book) } }
        assertTrue(indexed < rebuilt, "indexed $indexed ms per key press should beat rebuilding the index each time ($rebuilt ms)")
        assertTrue(indexed < 250, "search per key press: $indexed ms")
        assertEquals(T9.search(keys, book).map { it.contact.id }, T9.search(keys, ix).map { it.contact.id })
    }

    @Test fun pasteKeepsOnlyANumber() {
        assertEquals("+15550100", Paste.clean("Tel: +1 555-0100"))
        assertEquals("0639980001", Paste.clean("06 39 98 00 01"))
        assertEquals("*31#", Paste.clean("*31#"))
        assertNull(Paste.clean("hello"))
        assertNull(Paste.clean(null))
    }

    @Test fun emergencyAsDefaultDialerGoesThroughTelecomAndSimIsCarried() {
        assertEquals(DialAction.Emergency("112", viaTelecom = true),
            DialPlan.plan("112", CallChannel.WHATSAPP, isEmergency = true, canCall = true, installed = emptySet(), defaultDialer = true, simId = "a"))
        assertEquals(DialAction.Cellular("0639980001", false, simId = "b"),
            DialPlan.plan("0639980001", CallChannel.CELLULAR, false, true, emptySet(), simId = "b"))
    }

    // DESIGN.md §3: "55 50 12 34 56" — pairs from the left, display-only (never fed back into dialling).
    @Test fun pairGroupsDigitsFromTheLeft() {
        assertEquals("55 50 12 34 56", pairGroup("5550123456"))
        assertEquals("+15 55 01 00", pairGroup("+15550100"))
        assertEquals("", pairGroup(""))
        assertEquals("1", pairGroup("1"))
        assertEquals("*31#", pairGroup("*31#"))
    }

    @Test fun groupsKeepEveryIdForDelete() {
        val g = Recents.group(listOf(RecentCall(1, "0639980001", null, RecentKind.MISSED, 20, 0),
            RecentCall(2, "0639980001", null, RecentKind.MISSED, 10, 0)))
        assertEquals(listOf(1L, 2L), g.single().ids)
    }
}
