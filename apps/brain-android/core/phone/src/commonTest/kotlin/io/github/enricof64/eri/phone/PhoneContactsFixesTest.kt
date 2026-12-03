// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.ContactViews
import io.github.enricof64.eri.phone.domain.LinkedApp
import io.github.enricof64.eri.phone.domain.Mime
import io.github.enricof64.eri.phone.domain.NumberEntry
import io.github.enricof64.eri.phone.domain.NumberOrder
import io.github.enricof64.eri.phone.domain.PhoneKinds
import io.github.enricof64.eri.phone.domain.RawRow
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The Phone/Contacts fixes: favourite number order, per-number WhatsApp rows, which actions a number row gets. */
class PhoneContactsFixesTest {
    // invented numbers (no real person): two mobiles, one landline, and their digits as a WhatsApp id carries them
    private val M1 = "+33 6 00 00 00 01" // privacy-guard: allow (invented number)
    private val M1X = "+33600000001" // privacy-guard: allow (invented number)
    private val M2 = "+33 6 00 00 00 02" // privacy-guard: allow (invented number)
    private val M3 = "+33 6 00 00 00 03" // privacy-guard: allow (invented number)
    private val L1 = "+33 1 00 00 00 09" // privacy-guard: allow (invented number)
    private val L1X = "0033 1 00 00 00 09" // privacy-guard: allow (invented number)
    private val D1 = "33600000001" // privacy-guard: allow (invented number)
    private val D2 = "33600000002" // privacy-guard: allow (invented number)

    private val profile = "vnd.android.cursor.item/vnd.com.whatsapp.profile"
    private val voip = "vnd.android.cursor.item/vnd.com.whatsapp.voip.call"
    private val business = "vnd.android.cursor.item/vnd.com.whatsapp.w4b.profile"

    private fun phone(id: Long, n: String, type: Int) = RawRow(id, Mime.PHONE, mapOf("data1" to n, "data2" to type.toString()), "com.google")
    private fun wa(id: Long, mime: String, number: String) = RawRow(id, mime, mapOf("data1" to "$number@s.whatsapp.net", "data3" to "Message +$number"), "com.whatsapp") // privacy-guard: allow (invented id)

    private fun view(rows: List<RawRow>, clone: Boolean = false) =
        ContactViews.from(1, null, "Enrico", rows, emptyList(), cloneAvailable = clone)

    // --- favourites: the number that gets called ---

    @Test fun aMobileComesBeforeALandlineEvenWhenTheLandlineIsListedFirst() {
        val order = NumberOrder.order(listOf(NumberEntry(L1, 1), NumberEntry(M1, 2)))
        assertEquals(listOf(M1, L1), order)
    }

    @Test fun theNumberThePersonChoseBeatsEverything() {
        val entries = listOf(NumberEntry(M1, 2), NumberEntry(L1, 1), NumberEntry(M3, 2, superPrimary = true))
        assertEquals(L1, NumberOrder.order(entries, chosen = L1).first())
        // formatting does not matter for the match
        assertEquals(L1, NumberOrder.order(entries, chosen = L1X).first())
        assertEquals(M3, NumberOrder.order(entries).first())
    }

    @Test fun withoutAnyMobileTheOriginalOrderIsKept() {
        assertEquals(listOf("0100000004", "0100000005"), NumberOrder.order(listOf(NumberEntry("0100000004", 1), NumberEntry("0100000005", 3))))
        assertEquals(emptyList(), NumberOrder.order(emptyList()))
    }

    @Test fun theSameNumberListedTwiceIsOneAndKeepsTheMobileType() {
        val order = NumberOrder.order(listOf(NumberEntry(L1, 1), NumberEntry(M1, 7), NumberEntry(M1X, 2)))
        assertEquals(listOf(M1, L1), order)
    }

    @Test fun theContactPageKeepsTheMobileWhenAnotherAccountCallsTheSameNumberOther() {
        val v = view(listOf(phone(1, M1, 7), phone(2, M1X, 2)))
        assertEquals(1, v.phones.size)
        assertEquals(2, v.phones.single().typeCode)
    }

    // --- which actions a number row gets ---

    @Test fun everyNumberCanBeCalled() {
        listOf(null, 0, 1, 2, 3, 4, 5, 7, 12, 17).forEach { assertTrue(PhoneKinds.canCall(it), "type $it") }
    }

    @Test fun smsOnlyOnMobileLikeNumbers() {
        listOf(null, 2, 17, 7, 0).forEach { assertTrue(PhoneKinds.canSms(it), "type $it") }
        listOf(1, 3, 4, 5, 6, 12, 13).forEach { assertFalse(PhoneKinds.canSms(it), "type $it") }
    }

    @Test fun faxHasNoVideoAndNoSms() {
        listOf(4, 5, 13).forEach { assertTrue(PhoneKinds.isFax(it)); assertFalse(PhoneKinds.canVideo(it)); assertFalse(PhoneKinds.canSms(it)) }
        assertTrue(PhoneKinds.canVideo(2)); assertTrue(PhoneKinds.canVideo(1))
    }

    // --- WhatsApp: one row per number ---

    @Test fun twoMobilesGiveOneWhatsAppRowEachLabelledWithItsNumber() {
        val rows = listOf(
            phone(1, M1, 2), phone(2, M2, 2),
            wa(10, profile, D1), wa(11, voip, D1),
            wa(12, profile, D2),
        )
        val v = view(rows)
        assertEquals(2, v.linked.size)
        assertEquals(listOf(M1, M2), v.linked.map { it.number }.sortedBy { it })
        val first = v.linked.first { it.number == M1 }
        assertEquals(10L, first.messageRow); assertEquals(11L, first.voiceRow)
        val second = v.linked.first { it.number == M2 }
        assertEquals(12L, second.messageRow); assertNull(second.voiceRow)
    }

    @Test fun businessAndPlainWhatsAppOnTheSameNumberAreSeparateRows() {
        val v = view(listOf(phone(1, M1, 2), wa(10, profile, D1), wa(11, business, D1)))
        assertEquals(listOf("com.whatsapp", "com.whatsapp.w4b"), v.linked.map { it.packageName })
        assertTrue(v.linked.all { it.number == M1 })
    }

    @Test fun aWhatsAppNumberNotInThePhoneRowsShowsAsPlusDigits() {
        val v = view(listOf(wa(10, profile, D1)))
        assertEquals(M1X, v.linked.single().number)
    }

    @Test fun theDualMessengerRowFollowsEachMainWhatsAppNumber() {
        val rows = listOf(wa(10, profile, D1), wa(12, profile, D2))
        val v = view(rows, clone = true)
        val clones = v.linked.filter { it.packageName == LinkedApp.CLONE }
        assertEquals(v.linked.filter { it.packageName == "com.whatsapp" }.map { it.number }, clones.map { it.number })
        assertEquals(2, clones.size)
        assertTrue(view(rows, clone = false).linked.none { it.packageName == LinkedApp.CLONE })
    }

    @Test fun whatsAppNumberFallsBackToTheLabelDigitsAndGivesUpOnNothing() {
        val noJid = RawRow(1, profile, mapOf("data1" to "", "data3" to "Message $M1"), "com.whatsapp")
        assertEquals(M1X, ContactViews.whatsAppNumber(noJid, emptyList()))
        assertNull(ContactViews.whatsAppNumber(RawRow(2, profile, emptyMap(), "com.whatsapp"), emptyList()))
    }
}
