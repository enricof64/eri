package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.Change
import io.github.enricof64.eri.phone.domain.ContactAccount
import io.github.enricof64.eri.phone.domain.ContactAccounts
import io.github.enricof64.eri.phone.domain.ContactDiff
import io.github.enricof64.eri.phone.domain.ContactDraft
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.DialPlan
import io.github.enricof64.eri.phone.domain.EmailField
import io.github.enricof64.eri.phone.domain.Kind
import io.github.enricof64.eri.phone.domain.PhoneField
import io.github.enricof64.eri.phone.domain.PhoneLabel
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
        val after = ContactDraft(given = "Alice", family = " Example ", phones = listOf(PhoneField("+1 555 0100"), PhoneField("  ")),
            emails = listOf(EmailField("alice@example.com")), company = "Acme Care")
        val p = ContactDiff.plan(ContactDraft(phones = emptyList()), after)
        assertEquals(listOf(Kind.NAME, Kind.COMPANY, Kind.PHONE, Kind.EMAIL), p.map { (it as Change.Insert).kind })
        assertEquals("Example", (p[0] as Change.Insert).values["family"])
        assertEquals(PhoneLabel.MOBILE.type.toString(), (p[2] as Change.Insert).values["type"])
    }

    @Test fun editingDiffsRowByRow() {
        val before = ContactDraft(given = "Bob", nameRowId = 1, phones = listOf(PhoneField("0639980001", PhoneLabel.MOBILE, 10),
            PhoneField("0639980002", PhoneLabel.HOME, 11)), emails = listOf(EmailField("bob@example.com", 20)),
            notes = "old", notesRowId = 30, rawId = 5)
        val after = before.copy(phones = listOf(PhoneField("0639980001", PhoneLabel.WORK, 10), PhoneField("0639980003")),
            emails = emptyList(), notes = "")
        val p = ContactDiff.plan(before, after).toSet()
        assertEquals(setOf(
            Change.Delete(30),                                     // notes emptied
            Change.Delete(11),                                     // second phone removed
            Change.Update(10, Kind.PHONE, mapOf("number" to "0639980001", "type" to "3")), // label changed
            Change.Insert(Kind.PHONE, mapOf("number" to "0639980003", "type" to "2")),
            Change.Delete(20),                                     // e-mail removed
        ), p)
        // nothing changed: nothing to write
        assertTrue(ContactDiff.plan(before, before).isEmpty())
    }

    @Test fun onlyWritableAccounts() {
        val found = listOf(ContactAccount("com.whatsapp", "WhatsApp"), ContactAccount("com.google", "alice@example.com"),
            ContactAccount("at.bitfire.davdroid.address_book", "Nextcloud"), ContactAccount("vnd.sec.contact.phone", "vnd.sec.contact.phone"))
        val w = ContactAccounts.writable(found, setOf("com.google", "at.bitfire.davdroid.address_book"))
        assertEquals(listOf("vnd.sec.contact.phone", "com.google", "at.bitfire.davdroid.address_book"), w.map { it.type })
        // no local account seen: a device-local one (null) is offered first
        assertEquals(listOf<String?>(null, "com.google"), ContactAccounts.writable(listOf(ContactAccount("com.google", "a")), setOf("com.google")).map { it.type })
        assertEquals("Google · alice@example.com", ContactAccounts.label(found[1]))
    }
}
