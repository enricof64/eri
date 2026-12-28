// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.ContactAccount
import io.github.enricof64.eri.phone.domain.ContactAccountPolicy as P
import io.github.enricof64.eri.phone.domain.ContactAccounts
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ContactAccountPolicyTest {
    private val book = ContactAccount("at.bitfire.davdroid.address_book", "Contacts (alice eri) #16")
    private val other = ContactAccount("at.bitfire.davdroid.address_book", "Work (alice nc) #17")
    private val containers = listOf(ContactAccount("bitfire.at.davdroid", "alice eri"), ContactAccount("bitfire.at.davdroid", "alice nc"))
    private val google = listOf("a@example.org", "b@example.org", "c@example.org").map { ContactAccount("com.google", it) }
    private val sim = ContactAccount("com.android.contacts.sim", "SIM")
    private val apps = listOf(ContactAccount("com.whatsapp", "WhatsApp"), ContactAccount("org.telegram.messenger", "Telegram"),
        ContactAccount("org.thoughtcrime.securesms", "Signal"))
    private val found = listOf(book) + containers + google + sim + apps
    private val upload = setOf("com.google", "com.android.contacts.sim")

    @Test fun readOnlyTypes() {
        listOf("com.whatsapp", "com.whatsapp.w4b", "org.telegram.messenger", "org.thoughtcrime.securesms", "com.google.android.apps.meetings")
            .forEach { assertTrue(P.isReadOnlyType(it), it) }
        assertFalse(P.isReadOnlyType("com.google")); assertFalse(P.isReadOnlyType(null)); assertFalse(P.isReadOnlyType(book.type))
    }

    @Test fun projectionDropsOnlyTheRejectedColumn() {
        val base = listOf("_id", "account_type")
        val out = P.tolerantProjection(base, listOf("raw_contact_is_read_only", "custom_ringtone")) { "raw_contact_is_read_only" !in it }
        assertEquals(listOf("_id", "account_type", "custom_ringtone"), out)
        assertEquals(base, P.tolerantProjection(base, listOf("x")) { false })
    }

    private fun raw(id: Long, a: ContactAccount, ro: Boolean? = null) = P.RawInfo(id, a, ro)

    @Test fun chiaraCasePicksTheDavxBook() {
        val raws = listOf(raw(1, apps[0].copy(name = "a")), raw(2, ContactAccount("com.whatsapp", "b")), raw(3, ContactAccount("com.whatsapp.w4b", "c")),
            raw(4, ContactAccount("com.whatsapp.w4b", "d")), raw(5, apps[1]), raw(6, book))
        assertEquals(P.Pick.Editable(raws[5]), P.pick(raws, setOf(book)))
        // even when the writable set is empty (adapter hidden)
        assertEquals(P.Pick.Editable(raws[5]), P.pick(raws, emptySet()))
    }

    @Test fun threeErrorCases() {
        assertEquals(P.Pick.OnlyAppAccounts, P.pick(apps.mapIndexed { i, a -> raw(i + 1L, a) }, setOf(book)))
        assertEquals(P.Pick.OnlyAppAccounts, P.pick(emptyList(), setOf(book)))
        assertEquals(P.Pick.ReadOnlyBook, P.pick(listOf(raw(1, apps[0]), raw(2, book, ro = true)), setOf(book)))
        // a row-level flag on a non-DAV account is just not editable
        assertEquals(P.Pick.OnlyAppAccounts, P.pick(listOf(raw(1, google[0], ro = true)), setOf(google[0])))
        // the third case (provider failure) is ContactsWriter.Loaded.Failed: it never reaches the policy
    }

    @Test fun logLineHasOnlyAccountFacts() {
        val raws = listOf(raw(1, apps[0]), raw(2, book))
        val line = P.logLine(raws, P.pick(raws, setOf(book)))
        assertTrue("com.whatsapp/WhatsApp=app-account" in line)
        assertTrue("at.bitfire.davdroid.address_book/Contacts (alice eri) #16=editable" in line)
        assertTrue(line.endsWith("Editable"))
    }

    @Test fun writableNeverHasContainersOrAppAccounts() {
        val w = ContactAccounts.writable(found, upload)
        assertFalse(w.any { it.type == "bitfire.at.davdroid" })
        assertFalse(w.any { P.isReadOnlyType(it.type) })
        assertTrue(book in w && google.all { it in w })
    }

    @Test fun chooserDefaultsToDavxBooksOnly() {
        val w = ContactAccounts.writable(found, upload)
        assertEquals(listOf(book), P.chooser(w, null))
        assertEquals(listOf(book, other), P.chooser(ContactAccounts.writable(found + other, upload), null).sortedBy { it.name })
    }

    @Test fun chooserFallsBackToAllWritableWithoutDavx() {
        val w = ContactAccounts.writable(google + apps, upload)
        assertEquals(w, P.chooser(w, null))
        assertEquals(listOf<String?>(null, "com.google", "com.google", "com.google"), w.map { it.type })
    }

    @Test fun chooserHonoursTheSettingsChoice() {
        val w = ContactAccounts.writable(found, upload)
        assertEquals(listOf(google[1]), P.chooser(w, setOf(P.key(google[1]))))
        // a stale choice (account gone) falls back to the default
        assertEquals(listOf(book), P.chooser(w, setOf("com.google|gone@example.org")))
    }

    @Test fun preferredIsLastThenEriBookThenBiggest() {
        val books = listOf(other, book)
        assertEquals(book, P.preferred(books, mapOf(other to 600, book to 3), null))
        assertEquals(other, P.preferred(books, mapOf(other to 600, book to 3), other))
        val plain = listOf(ContactAccount(book.type, "Contacts (alice nc) #1"), ContactAccount(book.type, "Contacts (bob nc) #2"))
        assertEquals(plain[1], P.preferred(plain, mapOf(plain[0] to 2, plain[1] to 9), null))
    }
}
