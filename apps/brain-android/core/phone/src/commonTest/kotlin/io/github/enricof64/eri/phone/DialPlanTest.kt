// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.ChannelChoices
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.DialPlan
import kotlin.test.Test
import kotlin.test.assertEquals

class DialPlanTest {
    private val both = setOf("com.whatsapp", "com.whatsapp.w4b")

    @Test fun emergencyAlwaysGoesToTheSystemDialer() {
        for (ch in CallChannel.entries) {
            assertEquals(DialAction.Emergency("112"), DialPlan.plan("112", ch, isEmergency = true, canCall = true, installed = both))
        }
    }

    @Test fun cellularWithAndWithoutPermission() {
        assertEquals(DialAction.Cellular("0639980001", prefillOnly = false), DialPlan.plan("0639980001", CallChannel.CELLULAR, false, true, both))
        assertEquals(DialAction.Cellular("0639980001", prefillOnly = true), DialPlan.plan("0639980001", CallChannel.CELLULAR, false, false, both))
        assertEquals(DialAction.Invalid(""), DialPlan.plan("  ", CallChannel.CELLULAR, false, true, both))
    }

    @Test fun whatsappUsesTheVoipRowWhenThere() {
        val a = DialPlan.plan("06 39 98 00 01", CallChannel.WHATSAPP_BUSINESS, false, true, both,
            voipRow = { pkg -> if (pkg == "com.whatsapp.w4b") 42L else null })
        assertEquals(DialAction.WhatsAppVoip("com.whatsapp.w4b", 42L), a)
    }

    @Test fun whatsappFallsBackToTheChatThenToCellular() {
        // no synced row: the chat, with international digits (national French number → +33)
        assertEquals(DialAction.WhatsAppChat("com.whatsapp", "33639980001"),
            DialPlan.plan("06 39 98 00 01", CallChannel.WHATSAPP, false, true, both))
        // not installed on THIS phone: cellular, saying why
        assertEquals(DialAction.Cellular("0639980001", false, CallChannel.WHATSAPP_BUSINESS),
            DialPlan.plan("0639980001", CallChannel.WHATSAPP_BUSINESS, false, true, setOf("com.whatsapp")))
        // a number WhatsApp cannot address
        assertEquals(DialAction.Cellular("3131", false, CallChannel.WHATSAPP),
            DialPlan.plan("3131", CallChannel.WHATSAPP, false, true, both))
    }

    @Test fun askLeavesThePackageOpenForDualMessenger() {
        assertEquals(DialAction.WhatsAppChat(null, "15550100"), DialPlan.plan("+1 555 0100", CallChannel.WHATSAPP_ASK, false, true, both))
        assertEquals(DialAction.Cellular("+1 555 0100", false, CallChannel.WHATSAPP_ASK),
            DialPlan.plan("+1 555 0100", CallChannel.WHATSAPP_ASK, false, true, emptySet()))
    }

    @Test fun choicesAreKeyedByTheLastNineDigits() {
        var m = ChannelChoices.set(emptyMap(), listOf("+33 6 39 98 00 01", "0033639980001"), CallChannel.WHATSAPP_BUSINESS)
        assertEquals(mapOf("639980001" to "whatsapp_business"), m)
        assertEquals(CallChannel.WHATSAPP_BUSINESS, ChannelChoices.channelFor(m, listOf("06 39 98 00 01")))
        assertEquals(CallChannel.CELLULAR, ChannelChoices.channelFor(m, listOf("0700000000")))
        m = ChannelChoices.set(m, listOf("0639980001"), CallChannel.CELLULAR)
        assertEquals(emptyMap(), m)
        assertEquals(CallChannel.CELLULAR, CallChannel.fromWire("telegram"))
        assertEquals(CallChannel.entries, CallChannel.entries.map { CallChannel.fromWire(it.wire) })
    }
}
