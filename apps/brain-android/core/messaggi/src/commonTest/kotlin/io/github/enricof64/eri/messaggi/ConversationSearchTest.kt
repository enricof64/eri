// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.MAX_SEARCH_MESSAGES
import io.github.enricof64.eri.messaggi.domain.findSearchMatches
import io.github.enricof64.eri.messaggi.domain.foldForSearch
import io.github.enricof64.eri.messaggi.domain.searchMatchRanges
import io.github.enricof64.eri.messaggi.domain.searchableText
import io.github.enricof64.eri.messaggi.domain.shouldLoadMoreForSearch
import io.github.enricof64.eri.messaggi.domain.stepSearchMatch
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ConversationSearchTest {
    private fun msg(id: String, body: String, type: String = "m.text", filename: String? = null) =
        ChatMessage(id, "!r:x", "@a:x", "A", body, 1L, mine = false, msgtype = type, mediaFilename = filename)

    @Test fun foldKeepsLengthAndIgnoresCaseAndAccents() {
        assertEquals("perche", foldForSearch("Perché"))
        assertEquals("Perché".length, foldForSearch("Perché").length)
    }

    @Test fun matchesAreCaseAndAccentInsensitiveAndOrdered() {
        val ms = listOf(msg("1", "Ciao come va"), msg("2", "niente"), msg("3", "CIAO!"), msg("4", "perché no"))
        assertEquals(listOf("1", "3"), findSearchMatches(ms, "ciao"))
        assertEquals(listOf("4"), findSearchMatches(ms, "PERCHE"))
        assertTrue(findSearchMatches(ms, "  ").isEmpty())
    }

    @Test fun mediaPlaceholdersAreNotSearchedButFileNamesAre() {
        val ms = listOf(msg("1", "IMG_2024.jpg", "m.image"), msg("2", "Fattura", "m.file", filename = "fattura-marzo.pdf"), msg("3", "x", "m.notice"))
        assertNull(searchableText(ms[0]))
        assertNull(searchableText(ms[2]))
        assertEquals(listOf("2"), findSearchMatches(ms, "marzo"))
        assertTrue(findSearchMatches(ms, "img").isEmpty())
    }

    @Test fun rangesCoverEveryOccurrence() {
        assertEquals(listOf(0..1, 3..4), searchMatchRanges("aa aa", "aa"))
        assertEquals(listOf(0..0, 4..4), searchMatchRanges("É xxé", "e"))
    }

    @Test fun stepWrapsAndStartsAtNewest() {
        val m = listOf("a", "b", "c")
        assertEquals("c", stepSearchMatch(m, null, towardsNewer = false))
        assertEquals("b", stepSearchMatch(m, "c", towardsNewer = false))
        assertEquals("c", stepSearchMatch(m, "a", towardsNewer = false))
        assertEquals("a", stepSearchMatch(m, "c", towardsNewer = true))
        assertEquals("c", stepSearchMatch(m, "gone", towardsNewer = true))
        assertNull(stepSearchMatch(emptyList(), "a", towardsNewer = true))
    }

    @Test fun paginationStopsAtCapOrEndOfHistory() {
        assertTrue(shouldLoadMoreForSearch(10, true))
        assertFalse(shouldLoadMoreForSearch(10, false))
        assertFalse(shouldLoadMoreForSearch(MAX_SEARCH_MESSAGES, true))
    }
}
