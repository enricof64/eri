// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.urgentcall

import io.github.enricof64.eri.shared.push.UrgentCall
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The replay guard of the assistant's calls: an id is accepted once, survives a restart (the string is the whole state), and is forgotten after a day. */
class PersistentSeenCallsTest {
    private val now = 1_800_000_000_000L
    private fun id(n: Int) = "uc_" + n.toString(16).padStart(24, '0')

    private class Disk(var text: String = "")

    private fun store(d: Disk) = PersistentSeenCalls({ d.text }, { d.text = it })

    @Test fun anIdIsAcceptedOnce() {
        val d = Disk()
        assertTrue(store(d).claim(id(1), now))
        assertFalse(store(d).claim(id(1), now + 1_000))     // a new object on the same disk: a restart
        assertTrue(store(d).claim(id(2), now + 2_000))
    }

    @Test fun anIdIsForgottenAfterADay() {
        val d = Disk()
        assertTrue(store(d).claim(id(1), now))
        assertTrue(store(d).claim(id(1), now + UrgentCall.SEEN_FOR_MS + 1))
    }

    @Test fun theListIsBounded() {
        val d = Disk()
        val s = store(d)
        repeat(UrgentCall.SEEN_MAX + 5) { s.claim(id(it), now + it) }
        assertEquals(UrgentCall.SEEN_MAX, PersistentSeenCalls.decode(d.text, now + 1_000).size)
        assertTrue(s.claim(id(0), now + 1_000))             // the oldest fell out
        assertFalse(s.claim(id(UrgentCall.SEEN_MAX + 4), now + 1_000))
    }

    @Test fun garbageOnDiskIsIgnored() {
        val d = Disk("nonsense,uc_bad:12,:5,${id(7)}:notanumber,${id(8)}:$now")
        assertFalse(store(d).claim(id(8), now + 1))
        assertTrue(store(d).claim(id(7), now + 1))
    }
}
