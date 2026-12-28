// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.AssistantFavourite
import io.github.enricof64.eri.phone.domain.AssistantFavourite.Item
import io.github.enricof64.eri.phone.domain.PhoneContact
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class AssistantFavouriteTest {
    private val nova = PhoneContact(1, "Nova", listOf("+1 555 0101"), starred = true)
    private val luna = PhoneContact(2, "Luna", listOf("+1 555 0102"), starred = true)
    private val other = PhoneContact(3, "Orion", listOf("+1 555 0103"), starred = false)

    @Test fun nameFallsBackToDefault() {
        assertEquals("ERI", AssistantFavourite.displayName(null))
        assertEquals("ERI", AssistantFavourite.displayName("   "))
        assertEquals("ERI", AssistantFavourite.displayName("x".repeat(60)))
        assertEquals("Vesper", AssistantFavourite.displayName(" Vesper "))
    }

    @Test fun assistantIsAlwaysFirstThenStarredOnly() {
        val items = AssistantFavourite.items(listOf(luna, other, nova), "Vesper")
        assertEquals(listOf(Item.Assistant("Vesper"), Item.Contact(luna), Item.Contact(nova)), items)
    }

    @Test fun rowSurvivesNoFavouritesAndNoName() {
        assertEquals(listOf<Item>(Item.Assistant("ERI")), AssistantFavourite.items(emptyList(), null))
        assertEquals(listOf<Item>(Item.Assistant("ERI")), AssistantFavourite.items(listOf(other), null))
    }

    @Test fun keypadSearchFindsTheNameByT9() {
        // V-E-S-P-E-R = 8 3 7 7 3 7
        assertTrue(AssistantFavourite.matchesQuery("837", "Vesper"))
        assertTrue(AssistantFavourite.matchesQuery("83773", "Vesper"))
        assertFalse(AssistantFavourite.matchesQuery("8", "Vesper"))
        assertFalse(AssistantFavourite.matchesQuery("555", "Vesper"))
        assertFalse(AssistantFavourite.matchesQuery("", "Vesper"))
        // default name when none is cached: E-R-I = 3 7 4
        assertTrue(AssistantFavourite.matchesQuery("37", null))
    }

    @Test fun tapCallsInsideThePhoneWheneverThereIsAnAccount() {
        // the call no longer depends on ERI Chat being installed
        assertEquals(AssistantFavourite.Tap.START_CALL, AssistantFavourite.tap(hasProfile = true, chatInstalled = false))
        assertEquals(AssistantFavourite.Tap.START_CALL, AssistantFavourite.tap(hasProfile = true, chatInstalled = true))
    }

    @Test fun tapWithoutAccountFallsBackToChatThenSaysSo() {
        assertEquals(AssistantFavourite.Tap.CHAT_CALL, AssistantFavourite.tap(hasProfile = false, chatInstalled = true))
        assertEquals(AssistantFavourite.Tap.NO_ACCOUNT, AssistantFavourite.tap(hasProfile = false, chatInstalled = false))
    }

    @Test fun refreshIsThrottledButNeverStuck() {
        assertTrue(AssistantFavourite.refreshDue(null, 1_000))
        assertFalse(AssistantFavourite.refreshDue(1_000, 1_000 + AssistantFavourite.REFRESH_MIN_GAP_MS - 1))
        assertTrue(AssistantFavourite.refreshDue(1_000, 1_000 + AssistantFavourite.REFRESH_MIN_GAP_MS))
        assertTrue(AssistantFavourite.refreshDue(5_000, 1_000)) // clock went back
    }

    @Test fun lastCachedNameSurvivesUntilSomethingBetterArrives() {
        // a failed refresh leaves the cached value in place: the display keeps it, ERI only when nothing is known
        assertEquals("Vesper", AssistantFavourite.displayName("Vesper"))
        assertEquals("ERI", AssistantFavourite.displayName(null))
    }
}
