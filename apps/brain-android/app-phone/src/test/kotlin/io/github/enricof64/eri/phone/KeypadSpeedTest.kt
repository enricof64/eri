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
     * A wall-clock budget (and even a best-of-N wall-clock comparison) flaked on shared CI
     * runners: the two measurements ran one after the other, so a slow patch of the machine
     * (a noisy neighbour, a CPU frequency or GC phase) could fall on one of them only. This
     * checks the RELATIVE fact the design promises, and removes that noise at the source:
     * the two variants are measured interleaved (same machine state for both) and in THIS
     * thread's CPU time (time spent descheduled is not counted), best of several rounds.
     * A key press on the prebuilt index must beat the same search that rebuilds the index
     * each time. There is no absolute millisecond bound.
     */
    @Test fun aKeyPressSearchIsFast() {
        val ix = T9.index(book)
        val keys = "62742"
        // java.lang.management is not on the Android compile classpath of the unit tests: reached by reflection (JVM at run time).
        val cpuNanos: (() -> Long)? = runCatching {
            val bean = Class.forName("java.lang.management.ManagementFactory").getMethod("getThreadMXBean").invoke(null)
            val m = Class.forName("java.lang.management.ThreadMXBean").getMethod("getCurrentThreadCpuTime")
            val f = { m.invoke(bean) as Long }
            f().also { check(it >= 0) }
            f
        }.getOrNull()
        fun clock(): Long = cpuNanos?.invoke() ?: System.nanoTime()
        fun round(block: (String) -> Unit): Double {
            val t0 = clock()
            for (k in 1..keys.length) block(keys.take(k))
            return (clock() - t0) / 1e6 / keys.length
        }
        repeat(3) { round { T9.search(it, ix); T9.search(it, book) } } // warm-up (JIT)
        var indexed = Double.MAX_VALUE
        var rebuilt = Double.MAX_VALUE
        repeat(9) {
            indexed = minOf(indexed, round { T9.search(it, ix) })
            rebuilt = minOf(rebuilt, round { T9.search(it, book) })
        }
        assertTrue(indexed < rebuilt, "indexed $indexed ms per key press should beat rebuilding the index each time ($rebuilt ms)")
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
