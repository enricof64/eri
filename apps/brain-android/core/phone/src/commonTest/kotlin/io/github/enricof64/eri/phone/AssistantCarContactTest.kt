// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.AssistantCarContact
import io.github.enricof64.eri.phone.domain.AssistantCarContact.Action
import io.github.enricof64.eri.phone.domain.AssistantCarContact.Existing
import io.github.enricof64.eri.phone.domain.AssistantCarContact.Redirect
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class AssistantCarContactTest {
    private val ok = Existing(7, "Vesper", starred = true, numberOk = true)

    @Test fun reservedNumberMatchesAnySpelling() {
        assertTrue(AssistantCarContact.isReserved("+9990000000"))
        assertTrue(AssistantCarContact.isReserved("+999 000 0000"))
        assertTrue(AssistantCarContact.isReserved("00 999 0000000"))
        assertFalse(AssistantCarContact.isReserved("+1 555 0101"))
        assertFalse(AssistantCarContact.isReserved("99900000001"))
        assertFalse(AssistantCarContact.isReserved(null))
        assertFalse(AssistantCarContact.isReserved(""))
    }

    @Test fun onlyTheReservedNumberIsTakenOver() {
        assertEquals(Redirect.HANDLE_AS_ASSISTANT, AssistantCarContact.redirect("+9990000000"))
        assertEquals(Redirect.PASS, AssistantCarContact.redirect("+1 555 0101"))
        assertEquals(Redirect.PASS, AssistantCarContact.redirect("112"))
        assertEquals(Redirect.PASS, AssistantCarContact.redirect(null))
    }

    @Test fun createdWhenAllConditionsHold() {
        assertEquals(Action.Create("Vesper"), AssistantCarContact.plan(true, true, true, true, "Vesper", null))
        assertEquals(Action.Create("ERI"), AssistantCarContact.plan(true, true, true, true, null, null))
    }

    @Test fun renamedWhenTheAssistantIsRenamed() {
        assertEquals(Action.Update(7, "Nova"), AssistantCarContact.plan(true, true, true, true, "Nova", ok))
        assertEquals(Action.None, AssistantCarContact.plan(true, true, true, true, "Vesper", ok))
    }

    @Test fun repairedWhenStarOrNumberWasLost() {
        assertEquals(Action.Update(7, "Vesper"), AssistantCarContact.plan(true, true, true, true, "Vesper", ok.copy(starred = false)))
        assertEquals(Action.Update(7, "Vesper"), AssistantCarContact.plan(true, true, true, true, "Vesper", ok.copy(numberOk = false)))
    }

    @Test fun removedWhenAnyConditionFails() {
        assertEquals(Action.Remove(7), AssistantCarContact.plan(false, true, true, true, "Vesper", ok))
        assertEquals(Action.Remove(7), AssistantCarContact.plan(true, true, false, true, "Vesper", ok))
        assertEquals(Action.Remove(7), AssistantCarContact.plan(true, true, true, false, "Vesper", ok))
    }

    @Test fun nothingCreatedWhenSomethingIsMissing() {
        assertEquals(Action.None, AssistantCarContact.plan(false, true, true, true, "Vesper", null))
        assertEquals(Action.None, AssistantCarContact.plan(true, false, true, true, "Vesper", null))
        assertEquals(Action.None, AssistantCarContact.plan(true, true, false, true, "Vesper", null))
        assertEquals(Action.None, AssistantCarContact.plan(true, true, true, false, "Vesper", null))
        // cannot write: cannot remove either, and says nothing
        assertEquals(Action.None, AssistantCarContact.plan(false, false, true, true, "Vesper", ok))
    }

    // ── the server's own card (SPEC 1005) ─────────────────────────────────────
    private val card = AssistantCarContact.SyncedCard(contactId = 9, starred = false, favouriteMarker = true, numbers = listOf("+1 555 0100"))

    @Test fun theServerCardWinsOverTheLocalContact() {
        assertEquals(Action.None, AssistantCarContact.plan(true, true, true, true, "Vesper", null, syncedCard = card))
        assertEquals(Action.Remove(7), AssistantCarContact.plan(true, true, true, true, "Vesper", ok, syncedCard = card))
    }

    @Test fun theCardIsStarredOnlyFromItsMarker() {
        assertTrue(AssistantCarContact.shouldStar(card))
        assertFalse(AssistantCarContact.shouldStar(card.copy(starred = true)))
        assertFalse(AssistantCarContact.shouldStar(card.copy(favouriteMarker = false)))
        assertFalse(AssistantCarContact.shouldStar(null))
    }

    @Test fun callsToTheCardNumberAreRedirectedOnlyWhileTheSwitchIsOnAndTheRoleHeld() {
        val on = AssistantCarContact.redirectNumbers(card, true, true, true)
        assertEquals(setOf("+1 555 0100"), on)
        assertEquals(Redirect.HANDLE_AS_ASSISTANT, AssistantCarContact.redirect("+15550100", on))
        assertEquals(Redirect.HANDLE_AS_ASSISTANT, AssistantCarContact.redirect("0015550100".removePrefix("00"), on))
        assertEquals(Redirect.PASS, AssistantCarContact.redirect("+15550101", on))
        assertTrue(AssistantCarContact.redirectNumbers(card, false, true, true).isEmpty())
        assertTrue(AssistantCarContact.redirectNumbers(card, true, false, true).isEmpty())
        assertTrue(AssistantCarContact.redirectNumbers(card, true, true, false).isEmpty())
        assertTrue(AssistantCarContact.redirectNumbers(null, true, true, true).isEmpty())
        assertEquals(Redirect.PASS, AssistantCarContact.redirect("+15550100", emptySet()))
    }

    @Test fun numbersMatchBySpellingOrLastNineDigits() {
        assertTrue(AssistantCarContact.sameNumber("+1 555 0100", "15550100"))
        assertTrue(AssistantCarContact.sameNumber("+39 333 123 4567", "3331234567"))
        assertFalse(AssistantCarContact.sameNumber("555", "5550100"))
        assertFalse(AssistantCarContact.sameNumber(null, "123456789"))
    }
}
