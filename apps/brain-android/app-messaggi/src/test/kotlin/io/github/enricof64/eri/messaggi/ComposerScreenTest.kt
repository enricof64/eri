// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.MessagingAccount
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.ui.channelDetail
import io.github.enricof64.eri.messaggi.ui.channelShortLabel
import io.github.enricof64.eri.messaggi.ui.channelSourceName
import io.github.enricof64.eri.messaggi.ui.initialsOf
import kotlin.test.Test
import kotlin.test.assertEquals

/** Restyle stage 4, DESIGN.md §3 "Nuovo messaggio" — the pure helpers behind the "INVIA CON"
 * grid's tile labels/detail line and the "CONTATTI" row avatars. */
class ComposerScreenTest {
    private val categories = listOf(
        ChatCategory("wa-fr", "+33 6 39 98 xx xx", RoomSource.WHATSAPP),
        ChatCategory("wa-it", "+39 345 xx xx xxx", RoomSource.WHATSAPP),
        ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS),
    )

    private val waFr = ComposerChannel.Bridge(MessagingAccount("wa-fr", "+33 6 39 98 xx xx", RoomSource.WHATSAPP, null, "!mgmt1:example.org"))
    private val waIt = ComposerChannel.Bridge(MessagingAccount("wa-it", "+39 345 xx xx xxx", RoomSource.WHATSAPP, null, "!mgmt2:example.org"))
    private val smsRcs = ComposerChannel.Bridge(MessagingAccount("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS, null, "!mgmt3:example.org"))
    private val nativeSms = ComposerChannel.NativeSms(subscriptionId = 1, simLabel = "IT")

    @Test fun firstWhatsappAccountShortensToWaFr() {
        assertEquals("WA FR", channelShortLabel(waFr, categories))
    }

    @Test fun secondWhatsappAccountShortensToWaIt() {
        assertEquals("WA IT", channelShortLabel(waIt, categories))
    }

    @Test fun smsRcsBridgeKeepsItsSharedLabel() {
        assertEquals("SMS/RCS", channelShortLabel(smsRcs, categories))
    }

    @Test fun nativeSmsShortLabelIsSmsPlusSimLabel() {
        assertEquals("SMS IT", channelShortLabel(nativeSms, categories))
    }

    @Test fun bridgeShortLabelFallsBackToASyntheticCategoryWhenNoneMatchesYet() {
        // A brand new bridge login whose category hasn't landed in a sync batch yet (see
        // channelApp/channelShortLabel's own doc) — never a crash, never a guessed country.
        val freshAccount = ComposerChannel.Bridge(MessagingAccount("wa-new", "+1 555 xx xx", RoomSource.WHATSAPP, null, "!mgmt4:example.org"))
        assertEquals("+1 555 xx xx", channelShortLabel(freshAccount, emptyList()))
    }

    @Test fun sourceNameIsWhatsappForABridgeAccount() {
        assertEquals("WHATSAPP", channelSourceName(waFr))
    }

    @Test fun sourceNameIsSmsRcsForTheSharedBridge() {
        assertEquals("SMS/RCS", channelSourceName(smsRcs))
    }

    @Test fun sourceNameIsSmsForTheNativeBypass() {
        assertEquals("SMS", channelSourceName(nativeSms))
    }

    @Test fun detailIsTheAccountsFullLabelForABridge() {
        assertEquals("+33 6 39 98 xx xx", channelDetail(waFr))
    }

    @Test fun detailIsTheChannelsOwnLabelForTheNativeBypass() {
        assertEquals("SMS IT · solo SMS", channelDetail(nativeSms))
    }

    // ── initialsOf (fixed this stage: a digit/symbol-led word never contributes an initial) ──

    @Test fun plainTwoWordNameTakesOneLetterFromEach() {
        assertEquals("MN", initialsOf("Marco Neri"))
    }

    @Test fun aLoneWordTakesTwoLetters() {
        assertEquals("AL", initialsOf("Alice"))
    }

    @Test fun aDigitLedBusinessNameSkipsToTheNextWord() {
        assertEquals("A", initialsOf("24/7 Artisan"))
    }

    @Test fun aParenthesisedSuffixIsSkipped() {
        assertEquals("G", initialsOf("Giulia (Palestra)"))
    }

    @Test fun twoGenuineWordsStillWinOverATrailingSymbolSuffix() {
        assertEquals("GB", initialsOf("Giulia Bianchi (Palestra)"))
    }

    @Test fun blankNameFallsBackToAPlaceholder() {
        assertEquals("?", initialsOf("   "))
    }
}
