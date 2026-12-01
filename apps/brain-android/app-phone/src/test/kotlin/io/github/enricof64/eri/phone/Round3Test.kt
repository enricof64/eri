// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.Change
import io.github.enricof64.eri.phone.domain.ContactAccount
import io.github.enricof64.eri.phone.domain.ContactAccounts
import io.github.enricof64.eri.phone.domain.ContactDiff
import io.github.enricof64.eri.phone.domain.ContactDraft
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.DialPlan
import io.github.enricof64.eri.phone.domain.DataRow
import io.github.enricof64.eri.phone.domain.Mime
import io.github.enricof64.eri.phone.domain.ShellChat
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class Round3Test {
    private val wa = setOf("com.whatsapp", "com.whatsapp.w4b")

    @Test fun theDualMessengerClone() {
        assertEquals(DialAction.WhatsAppClone("33639980001", viaShell = true),
            DialPlan.plan("06 39 98 00 01", CallChannel.WHATSAPP_CLONE, false, true, wa, clone = true, shell = true))
        assertEquals(DialAction.WhatsAppClone("33639980001", viaShell = false),
            DialPlan.plan("06 39 98 00 01", CallChannel.WHATSAPP_CLONE, false, true, wa, clone = true, shell = false))
        // no clone on this phone: the chooser, else the network
        assertEquals(DialAction.WhatsAppChat(null, "33639980001"), DialPlan.plan("0639980001", CallChannel.WHATSAPP_CLONE, false, true, wa))
        assertEquals(DialAction.Cellular("0639980001", false, CallChannel.WHATSAPP_CLONE),
            DialPlan.plan("0639980001", CallChannel.WHATSAPP_CLONE, false, true, emptySet()))
        assertEquals(CallChannel.WHATSAPP_CLONE, CallChannel.fromWire("whatsapp_clone"))
    }

    @Test fun theShellOnlyOpensAWhatsAppChat() {
        assertTrue(ShellChat.allowed("https://wa.me/33639980001", "com.whatsapp", 95))
        assertFalse(ShellChat.allowed("https://wa.me/33639980001; rm -rf /", "com.whatsapp", 95))
        assertFalse(ShellChat.allowed("https://evil.example.com/x", "com.whatsapp", 95))
        assertFalse(ShellChat.allowed("https://wa.me/33639980001", "com.android.settings", 95))
        assertFalse(ShellChat.allowed("https://wa.me/33639980001", "com.whatsapp", 0))
        assertEquals(listOf("am", "start", "--user", "95", "-a", "android.intent.action.VIEW", "-d", "https://wa.me/1", "-p", "com.whatsapp"),
            ShellChat.command("https://wa.me/1", "com.whatsapp", 95))
    }

    @Test fun aNewContactInsertsOnlyWhatIsFilled() {
        val after = ContactDraft(rows = listOf(
            DataRow(Mime.NAME, mapOf("data2" to "Alice", "data3" to " Example ")),
            DataRow(Mime.PHONE, mapOf("data1" to "+1 555 0100", "data2" to "2")),
            DataRow(Mime.PHONE, mapOf("data1" to "  ", "data2" to "2")),
            DataRow(Mime.EMAIL, mapOf("data1" to "alice@example.com", "data2" to "1")),
            DataRow(Mime.ORG, mapOf("data1" to "Acme Care", "data4" to "", "data2" to "1")),
            DataRow(Mime.RELATION, mapOf("data1" to "Bob", "data2" to "14")),
            DataRow(Mime.EVENT, mapOf("data1" to "1980-05-12", "data2" to "3")),
        ))
        val p = ContactDiff.plan(ContactDraft(rows = emptyList()), after)
        assertEquals(listOf(Mime.NAME, Mime.PHONE, Mime.EMAIL, Mime.ORG, Mime.RELATION, Mime.EVENT), p.map { (it as Change.Insert).mime })
        assertEquals("Example", (p[0] as Change.Insert).values["data3"])
        // empty columns are not written
        assertEquals(setOf("data1", "data2"), (p[3] as Change.Insert).values.keys)
    }

    @Test fun editingDiffsRowByRowAndKeepsTheRest() {
        val before = ContactDraft(rawId = 5, rows = listOf(
            DataRow(Mime.NAME, mapOf("data2" to "Bob"), 1),
            DataRow(Mime.PHONE, mapOf("data1" to "0639980001", "data2" to "2"), 10),
            DataRow(Mime.PHONE, mapOf("data1" to "0639980002", "data2" to "1"), 11),
            DataRow(Mime.EMAIL, mapOf("data1" to "bob@example.com", "data2" to "1"), 20),
            DataRow(Mime.NOTE, mapOf("data1" to "old"), 30),
        ))
        val after = before.copy(rows = listOf(
            DataRow(Mime.NAME, mapOf("data2" to "Bob"), 1),
            DataRow(Mime.PHONE, mapOf("data1" to "0639980001", "data2" to "3"), 10),
            DataRow(Mime.PHONE, mapOf("data1" to "0639980003", "data2" to "2")),
            DataRow(Mime.NOTE, mapOf("data1" to ""), 30),
        ))
        assertEquals(setOf(
            Change.Delete(11), Change.Delete(20), Change.Delete(30),
            Change.Update(10, mapOf("data1" to "0639980001", "data2" to "3")),
            Change.Insert(Mime.PHONE, mapOf("data1" to "0639980003", "data2" to "2")),
        ), ContactDiff.plan(before, after).toSet())
        // nothing changed: nothing to write (and mimetypes the editor does not know are never in a draft)
        assertTrue(ContactDiff.plan(before, before).isEmpty())
    }

    @Test fun theDraftHelpers() {
        var d = ContactDraft()
        d = d.set(Mime.PHONE, 0, DataRow(Mime.PHONE, mapOf("data1" to "1")))
        d = d.add(DataRow(Mime.PHONE, mapOf("data1" to "2"))).remove(Mime.PHONE, 0)
        assertEquals(listOf("2"), d.of(Mime.PHONE).map { it["data1"] })
        assertFalse(ContactDraft().valid)
        assertTrue(d.set(Mime.NAME, 0, DataRow(Mime.NAME, mapOf("data2" to "Alice"))).valid)
        assertEquals("Dr Alice B Example Jr", ContactDraft(rows = listOf(DataRow(Mime.NAME,
            mapOf("data4" to "Dr", "data2" to "Alice", "data5" to "B", "data3" to "Example", "data6" to "Jr")))).displayName)
    }

    @Test fun onlyWritableAccounts() {
        val found = listOf(ContactAccount("com.whatsapp", "WhatsApp"), ContactAccount("com.google", "alice@example.com"),
            ContactAccount("at.bitfire.davdroid.address_book", "Nextcloud"), ContactAccount("vnd.sec.contact.phone", "vnd.sec.contact.phone"))
        val w = ContactAccounts.writable(found, setOf("com.google", "at.bitfire.davdroid.address_book"))
        assertEquals(listOf("vnd.sec.contact.phone", "com.google", "at.bitfire.davdroid.address_book"), w.map { it.type })
        // no local account seen: a device-local one (null) is offered first
        assertEquals(listOf<String?>(null, "com.google"), ContactAccounts.writable(listOf(ContactAccount("com.google", "a")), setOf("com.google")).map { it.type })
        assertEquals("Google · alice@example.com", ContactAccounts.label(found[1]))
        // a new contact goes to the last account used, else the DAVx⁵ address book
        assertEquals("at.bitfire.davdroid.address_book", ContactAccounts.default(w, null)?.type)
        assertEquals("com.google", ContactAccounts.default(w, ContactAccount("com.google", "alice@example.com"))?.type)
        assertEquals("Contacts · alice nc", ContactAccounts.label(ContactAccount("at.bitfire.davdroid.address_book", "Contacts (alice nc) #11")))
        assertEquals("Plain", ContactAccounts.label(ContactAccount("at.bitfire.davdroid.address_book", "Plain")))
    }

    private val davx = "at.bitfire.davdroid.address_book"

    @Test fun davxBookIsOfferedEvenWhenItsAdapterIsHidden() {
        // Android 11+ package visibility: getSyncAdapterTypes() returns only Google's adapter
        val seen = listOf(ContactAccounts.Seen(ContactAccount("com.google", "a@example.com"), 3),
            ContactAccounts.Seen(ContactAccount(davx, "Contacts (alice nc) #11"), 626))
        val r = ContactAccounts.collect(seen, emptyList(), setOf("com.google"))
        assertTrue(ContactAccounts.hasDavx(r))
        assertEquals(davx, ContactAccounts.default(r, null)?.type)
    }

    @Test fun emptyAndReadOnlyBooks() {
        val empty = ContactAccount(davx, "Contacts (alice nc) #12")
        val ro = ContactAccount(davx, "Shared (alice nc) #13")
        val r = ContactAccounts.collect(listOf(ContactAccounts.Seen(ro, 5, 5)), listOf(empty, ro), emptySet())
        assertTrue(empty in r)
        assertFalse(ro in r)
        // partly read-only is still writable
        assertTrue(ro in ContactAccounts.collect(listOf(ContactAccounts.Seen(ro, 5, 4)), emptyList(), emptySet()))
        assertFalse(ContactAccounts.hasDavx(ContactAccounts.collect(emptyList(), emptyList(), emptySet())))
    }

    @Test fun manifestQueriesSyncAdapters() {
        val m = java.io.File("src/main/AndroidManifest.xml").readText()
        assertTrue(m.contains("android.content.SyncAdapter"))
        assertFalse(m.contains("QUERY_ALL_PACKAGES"))
    }

    private fun loaded() = ContactDraft(rows = listOf(
        DataRow(Mime.NAME, mapOf("data2" to "Alice", "data3" to "Example"), rowId = 1),
        DataRow(Mime.PHONE, mapOf("data1" to "+1 555 0101", "data2" to "1"), rowId = 2),
        DataRow(Mime.EMAIL, mapOf("data1" to "alice@example.com", "data2" to "2"), rowId = 3),
        DataRow(Mime.NOTE, mapOf("data1" to "a note"), rowId = 4)), rawId = 7, contactId = 9, account = ContactAccount("at.bitfire.davdroid.address_book", "Contacts (alice nc)"))

    @Test fun addNumberInsertsExactlyOneRow() {
        val before = loaded()
        val after = before.withNumber("+1 555 0199")
        val plan = ContactDiff.plan(before, after)
        assertEquals(1, plan.size)
        val ins = plan.single() as Change.Insert
        assertEquals(Mime.PHONE, ins.mime)
        assertEquals("+1 555 0199", ins.values["data1"])
        assertEquals("2", ins.values["data2"]) // mobile
        assertEquals(before.rawId, after.rawId)
        assertEquals(before.account, after.account)
    }

    @Test fun addNumberSkipsOnesTheContactHasAndAddsABlankRow() {
        val before = loaded()
        assertEquals(before, before.withNumber("+15550101"))
        assertTrue(ContactDiff.plan(before, before.withNumber("+15550101")).isEmpty())
        val blank = before.withNumber("")
        assertEquals(2, blank.of(Mime.PHONE).size)
        assertTrue(ContactDiff.plan(before, blank).isEmpty()) // an empty row is not saved
        assertEquals(blank, blank.withNumber(""))
    }

    @Test fun pickerSearchesNameAndNumber() {
        val cs = listOf(io.github.enricof64.eri.phone.domain.PhoneContact(1, "Beatrice", listOf("+1 555 0103")),
            io.github.enricof64.eri.phone.domain.PhoneContact(2, "alba", listOf("+1 555 0102")))
        val f = io.github.enricof64.eri.phone.domain.ContactPicker::filter
        assertEquals(listOf("alba", "Beatrice"), f(cs, "").map { it.name })
        assertEquals(listOf("Beatrice"), f(cs, "BEA").map { it.name })
        assertEquals(listOf("alba"), f(cs, "5550102").map { it.name })
        assertTrue(f(cs, "zzz").isEmpty())
    }
}
