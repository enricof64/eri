// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.Backoff
import io.github.enricof64.eri.shared.net.CloseCodes
import io.github.enricof64.eri.shared.net.PendingActionResults
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class RestartResilienceTest {

    @Test fun backoffGrowsIsJitteredAndCapped() {
        val b = Backoff(baseMs = 1_000, capMs = 30_000, random = Random(7))
        val pauses = List(12) { b.next() }
        // each pause sits between half and the whole of min(cap, base * 2^n)
        pauses.forEachIndexed { n, p ->
            val ceiling = minOf(30_000L, 1_000L shl n)
            assertTrue(p in (ceiling / 2)..ceiling, "pause $n = $p outside ${ceiling / 2}..$ceiling")
        }
        assertTrue(pauses.all { it <= 30_000 })
        assertEquals(12, b.count)
        // the cap holds forever, even where the shift would overflow
        repeat(100) { assertTrue(b.next() <= 30_000) }
        b.reset()
        assertEquals(0, b.count)
        assertTrue(b.next() <= 1_000)
    }

    @Test fun backoffJitterDiffersBetweenPhones() {
        val a = List(6) { Backoff(random = Random(1)).also { b -> repeat(it) { b.next() } }.next() }
        val c = List(6) { Backoff(random = Random(2)).also { b -> repeat(it) { b.next() } }.next() }
        assertTrue(a != c)
    }

    @Test fun closeCode1012IsARestart() {
        val m = CloseCodes.toMessage(1012)
        assertIs<ServerMessage.Error>(m)
        assertEquals("server.restarting", m.code)
        // a normal close, an abnormal one, no code: not a restart
        assertNull(CloseCodes.toMessage(1000))
        assertNull(CloseCodes.toMessage(1006))
        assertNull(CloseCodes.toMessage(null))
    }

    @Test fun pendingResultsAreKeptByActionIdInOrderAndBounded() {
        val p = PendingActionResults(max = 3)
        assertTrue(p.isEmpty)
        p.remember(ClientMessage.ActionResult("srv_a", ok = true))
        p.remember(ClientMessage.ActionResult("srv_b", ok = false, error = "no"))
        // the same call answered again replaces the entry, it does not double it
        p.remember(ClientMessage.ActionResult("srv_a", ok = true))
        assertEquals(listOf("srv_b", "srv_a"), p.all().map { it.id })
        p.remember(ClientMessage.ActionResult("srv_c", ok = true))
        p.remember(ClientMessage.ActionResult("srv_d", ok = true))
        assertEquals(listOf("srv_a", "srv_c", "srv_d"), p.all().map { it.id })
        p.forget("srv_c")
        assertEquals(listOf("srv_a", "srv_d"), p.all().map { it.id })
        p.clear()
        assertTrue(p.isEmpty)
    }
}
