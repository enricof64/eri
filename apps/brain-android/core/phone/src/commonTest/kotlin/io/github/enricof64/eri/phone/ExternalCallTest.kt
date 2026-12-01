// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.ExternalCall
import io.github.enricof64.eri.phone.domain.ShellChat
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** SPEC §189.31: calls asked from the car / the pill keep the contact's channel and SIM. */
class ExternalCallTest {
    @Test fun noViaMeansTheContactsOwnChoice() {
        assertEquals(CallChannel.WHATSAPP_BUSINESS, ExternalCall.channel(null, CallChannel.WHATSAPP_BUSINESS))
        assertEquals(CallChannel.CELLULAR, ExternalCall.channel("", CallChannel.CELLULAR))
        // «chiedi» cannot ask anyone in the car: the main WhatsApp
        assertEquals(CallChannel.WHATSAPP, ExternalCall.channel(null, CallChannel.WHATSAPP_ASK))
    }

    @Test fun aNamedChannelWins() {
        assertEquals(CallChannel.CELLULAR, ExternalCall.channel("cell", CallChannel.WHATSAPP))
        assertEquals(CallChannel.WHATSAPP, ExternalCall.channel("whatsapp", CallChannel.CELLULAR))
        assertEquals(CallChannel.WHATSAPP_CLONE, ExternalCall.channel("whatsapp_clone", CallChannel.CELLULAR))
        assertEquals(CallChannel.CELLULAR, ExternalCall.channel("pigeon", CallChannel.CELLULAR))
    }

    @Test fun cellularGoesThroughTelecomWithItsSim() {
        val r = ExternalCall.route(DialAction.Cellular("+15550100", prefillOnly = false, simId = "sim-2"), shellReady = false)
        assertIs<ExternalCall.Route.Telecom>(r)
        assertEquals("sim-2", r.action.simId)
        assertIs<ExternalCall.Route.Fail>(ExternalCall.route(DialAction.Cellular("+15550100", prefillOnly = true), false))
    }

    @Test fun whatsAppNeedsTheShellAndNeverSilentlyBecomesCellular() {
        val wa = DialAction.WhatsAppVoip("com.whatsapp", 42)
        assertIs<ExternalCall.Route.ShellWhatsApp>(ExternalCall.route(wa, shellReady = true))
        assertEquals(ExternalCall.NEEDS_SHIZUKU, (ExternalCall.route(wa, shellReady = false) as ExternalCall.Route.Fail).reason)
        val fellBack = DialAction.Cellular("+15550100", prefillOnly = false, fellBackFrom = CallChannel.WHATSAPP)
        assertIs<ExternalCall.Route.Fail>(ExternalCall.route(fellBack, true, explicit = true))
        assertIs<ExternalCall.Route.Telecom>(ExternalCall.route(fellBack, true, explicit = false))
        assertIs<ExternalCall.Route.Fail>(ExternalCall.route(DialAction.WhatsAppChat("com.whatsapp", "15550100"), true))
        assertIs<ExternalCall.Route.Fail>(ExternalCall.route(DialAction.Emergency("112", viaTelecom = true), true))
    }

    @Test fun theShellOpensOnlyWhatsAppCallRows() {
        val row = "content://com.android.contacts/data/42"
        assertTrue(ShellChat.callAllowed(row, "vnd.android.cursor.item/vnd.com.whatsapp.voip.call", "com.whatsapp"))
        assertTrue(ShellChat.callAllowed(row, "vnd.android.cursor.item/vnd.com.whatsapp.w4b.voip.call", "com.whatsapp.w4b"))
        assertFalse(ShellChat.callAllowed("content://com.android.contacts/data/42; rm -rf /", "vnd.android.cursor.item/vnd.com.whatsapp.voip.call", "com.whatsapp"))
        assertFalse(ShellChat.callAllowed(row, "text/plain", "com.whatsapp"))
        assertFalse(ShellChat.callAllowed(row, "vnd.android.cursor.item/vnd.com.whatsapp.voip.call", "com.evil"))
        assertEquals(listOf("am", "start", "--user", "current", "-a", "android.intent.action.VIEW", "-d", row,
            "-t", "vnd.android.cursor.item/vnd.com.whatsapp.voip.call", "-p", "com.whatsapp"),
            ShellChat.callCommand(row, "vnd.android.cursor.item/vnd.com.whatsapp.voip.call", "com.whatsapp"))
    }
}
