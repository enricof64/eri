// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals

/** The notification rule for offered shares (invented names). */
class InviteNoticeTest {
    private fun inv(id: Long, status: String = "pending", created: Long = id) =
        Invitation(id = id, space = "nova", name = "Garden plans", status = status, created = created, from = "luna")

    @Test fun onlyPendingOffersNotSeenYetAreFresh() {
        val all = listOf(inv(1), inv(2, "accepted"), inv(3), inv(4, "declined"), inv(5, "expired"))
        assertEquals(listOf(3L), InviteNotice.fresh(all, seen = setOf(1)).map { it.id })
        assertEquals(listOf(3L, 1L), InviteNotice.fresh(all, seen = emptySet()).map { it.id })
    }

    @Test fun anAnsweredOfferLeavesTheRememberedSet() {
        assertEquals(setOf(3L), InviteNotice.remember(listOf(inv(1, "accepted"), inv(3))))
        assertEquals(emptySet(), InviteNotice.remember(emptyList()))
    }

    @Test fun theSetSurvivesStorageAndBadText() {
        assertEquals("1,5,9", InviteNotice.encode(setOf(9, 1, 5)))
        assertEquals(setOf(1L, 5L, 9L), InviteNotice.decode("1,5,9"))
        assertEquals(setOf(2L), InviteNotice.decode(" 2 ,x,,"))
        assertEquals(emptySet(), InviteNotice.decode(null))
    }
}
