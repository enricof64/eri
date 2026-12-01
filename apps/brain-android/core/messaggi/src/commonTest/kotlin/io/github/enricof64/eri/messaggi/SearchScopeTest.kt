// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.SearchScope
import io.github.enricof64.eri.messaggi.domain.findSearchMatches
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC §686: the type filters of an in-conversation search. */
class SearchScopeTest {
    private fun msg(id: String, body: String, mine: Boolean) =
        ChatMessage(eventId = id, roomId = "!r:e.org", sender = if (mine) "@me:e.org" else "@a:e.org", senderName = "x", body = body, timestampMillis = 0, mine = mine)

    private val all = listOf(
        msg("1", "la cucina nuova", false),
        msg("2", "guarda la cucina https://example.org/cucina", false),
        msg("3", "bella la cucina", true),
    )

    @Test fun allKeepsEveryMatch() = assertEquals(listOf("1", "2", "3"), findSearchMatches(all, "cucina"))
    @Test fun linksKeepsOnlyMessagesWithAUrl() = assertEquals(listOf("2"), findSearchMatches(all, "cucina", SearchScope.LINKS))
    @Test fun mineAndOthersSplitBySide() {
        assertEquals(listOf("3"), findSearchMatches(all, "cucina", SearchScope.MINE))
        assertEquals(listOf("1", "2"), findSearchMatches(all, "cucina", SearchScope.OTHERS))
    }
}
