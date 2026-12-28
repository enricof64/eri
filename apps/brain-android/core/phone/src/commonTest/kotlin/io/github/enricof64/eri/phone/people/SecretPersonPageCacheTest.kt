// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.people

import io.github.enricof64.eri.shared.profile.SecretStorage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class SecretPersonPageCacheTest {
    private class Mem : SecretStorage {
        val m = HashMap<String, String>()
        override fun get(key: String) = m[key]
        override fun put(key: String, value: String) { m[key] = value }
        override fun remove(key: String) { m.remove(key) }
    }

    @Test fun aCardIsKeptPerProfileAndNewestFirst() {
        val s = Mem(); var t = 0L
        val a = SecretPersonPageCache(s, "p1", { ++t })
        a.put(4, """{"x":1}""")
        assertEquals("""{"x":1}""" to 1L, a.get(4))
        assertNull(SecretPersonPageCache(s, "p2", { ++t }).get(4))              // another profile never reads it
        a.put(4, """{"x":2}"""); assertEquals("""{"x":2}""", a.get(4)!!.first)
    }

    @Test fun onlyTheLastTwentyAreKeptAndABrokenBlobIsNoCache() {
        val s = Mem(); val a = SecretPersonPageCache(s, "p1", { 1L })
        for (i in 1L..25L) a.put(i, "{}")
        assertNull(a.get(1)); assertEquals("{}", a.get(25)!!.first); assertEquals("{}", a.get(6)!!.first)
        s.m[SecretPersonPageCache.SLOT] = "not json"
        assertNull(a.get(25))
        a.put(7, "{}"); assertEquals("{}", a.get(7)!!.first)                    // and it heals on the next save
    }

    @Test fun noProfileNoCache() {
        val a = SecretPersonPageCache(Mem(), null, { 1L })
        a.put(4, "{}"); assertNull(a.get(4))
    }
}
