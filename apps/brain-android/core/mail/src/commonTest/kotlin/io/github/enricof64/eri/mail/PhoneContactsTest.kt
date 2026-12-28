// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** Recipient suggestions from the phone's address book and the server's: merged, de-duplicated, gated. Invented data only. */
class PhoneContactsTest {
    private var now = 1_798_000_000_000L
    private val backend = FakeMailBackend({ now })

    private fun TestScope.composer(serverOn: () -> Boolean = { true }): ComposeController {
        val c = ComposeController(backend, this, { now }, autosaveMs = 0, serverContacts = serverOn)
        c.start("home", ComposeMode.NEW); return c
    }

    @Test fun thePhoneComesFirstAndEachAddressOnce() {
        val phone = listOf(ContactSuggestion("Bob R.", listOf("bob@example.org")), ContactSuggestion("Eve Park", listOf("eve@example.org", "EVE@example.org")))
        val server = listOf(ContactSuggestion("Bob Rossi", listOf("Bob@example.org", "bob2@example.org")), ContactSuggestion("Carla Mendes", listOf("carla@work.example.org")))
        val m = ContactMerge.merge(phone, server)
        assertEquals(listOf("Bob R.", "Eve Park", "Bob Rossi", "Carla Mendes"), m.map { it.name })
        assertEquals(listOf("eve@example.org"), m[1].addresses); assertEquals(listOf("bob2@example.org"), m[2].addresses, "the server's duplicate address is dropped, its new one kept")
    }

    @Test fun aContactWithOnlyKnownAddressesDisappearsAndNonAddressesNeverShow() {
        val m = ContactMerge.merge(listOf(ContactSuggestion("A", listOf("a@example.org", "not an address"))), listOf(ContactSuggestion("A again", listOf("a@example.org"))))
        assertEquals(listOf(ContactSuggestion("A", listOf("a@example.org"))), m)
    }

    @Test fun theListIsCapped() {
        val many = (1..20).map { ContactSuggestion("P$it", listOf("p$it@example.org")) }
        assertEquals(ContactMerge.MAX, ContactMerge.merge(many, emptyList()).size)
    }

    @Test fun suggestionsMixThePhoneAndTheServer() = runTest {
        val c = composer(); advanceUntilIdle()
        c.phoneContacts = { listOf(ContactSuggestion("Bobby", listOf("bobby@example.net"))) }
        c.suggestFor("bo"); advanceTimeBy(300); advanceUntilIdle()
        assertEquals(listOf("Bobby", "Bob Rossi"), c.state.value!!.suggestions.map { it.name })
    }

    @Test fun aPhoneThatFailsOrIsAbsentFallsBackToTheServer() = runTest {
        val c = composer(); advanceUntilIdle()
        c.phoneContacts = { throw IllegalStateException("permission was taken back") }
        c.suggestFor("bo"); advanceUntilIdle()
        assertEquals(listOf("Bob Rossi"), c.state.value!!.suggestions.map { it.name })
        c.phoneContacts = null; c.suggestFor("ca"); advanceUntilIdle()
        assertEquals(listOf("Carla Mendes"), c.state.value!!.suggestions.map { it.name })
    }

    @Test fun theServerIsNotAskedWhenItHasNoContacts() = runTest {
        var asked = 0
        val b = object : MailBackend by backend { override suspend fun contacts(q: String): List<ContactSuggestion> { asked++; return backend.contacts(q) } }
        val c = ComposeController(b, this, { now }, autosaveMs = 0, serverContacts = { false })
        c.start("home", ComposeMode.NEW); advanceUntilIdle()
        c.phoneContacts = { listOf(ContactSuggestion("Bobby", listOf("bobby@example.net"))) }
        c.suggestFor("bo"); advanceUntilIdle()
        assertEquals(0, asked); assertEquals(listOf("Bobby"), c.state.value!!.suggestions.map { it.name })
        c.phoneContacts = null; c.suggestFor("bo"); advanceUntilIdle()
        assertTrue(c.state.value!!.suggestions.isEmpty())
    }
}
