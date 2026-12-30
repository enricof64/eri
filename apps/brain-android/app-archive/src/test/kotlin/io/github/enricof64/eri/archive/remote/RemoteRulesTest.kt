// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse

class RemoteRulesTest {
    @Test fun aTakenNameGetsANumberWithoutCaseMatters() {
        assertEquals("Report (2).pdf", RemoteRules.uniqueAmong("Report.pdf", listOf("report.PDF")))
        assertEquals("a (3).txt", RemoteRules.uniqueAmong("a.txt", listOf("a.txt", "a (2).txt")))
        assertEquals("free.txt", RemoteRules.uniqueAmong("free.txt", listOf("other.txt")))
    }

    @Test fun cacheNamesCarryNoSlashAndKeepPlacesApart() {
        val a = RemoteRules.cacheName("p1", "Plans/../x.txt")
        assertFalse('/' in a)
        assertEquals(false, RemoteRules.cacheName("p1", "a.txt") == RemoteRules.cacheName("p2", "a.txt"))
    }
}
