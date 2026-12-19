// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.cacheFileName
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

class MediaCacheNameTest {
    @Test fun anOrdinaryMediaIdKeepsItsHistoricalName() {
        assertEquals("msg-matrix.example-AbC123xyz", cacheFileName("matrix.example", "AbC123xyz"))
    }

    @Test fun aHostileIdBecomesAFlatBoundedName() {
        for (id in listOf("a/b", "../../x", "x".repeat(400), "a\u0000b")) {
            val n = cacheFileName("matrix.example", id)
            assertTrue('/' !in n && n.length < 100 && n.startsWith("msg-h-"), n)
        }
        assertNotEquals(cacheFileName("s", "a/b"), cacheFileName("s", "a_b"))
    }
}
