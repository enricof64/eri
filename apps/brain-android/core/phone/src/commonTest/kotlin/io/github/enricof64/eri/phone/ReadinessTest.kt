// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.AutoRecord
import io.github.enricof64.eri.phone.domain.AutoRecordMode
import io.github.enricof64.eri.phone.domain.CallChannel
import io.github.enricof64.eri.phone.domain.DialAction
import io.github.enricof64.eri.phone.domain.DialPlan
import io.github.enricof64.eri.phone.domain.Mmi
import io.github.enricof64.eri.phone.domain.ReplyTemplates
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ReadinessTest {
    @Test fun codesAreNotNumbers() {
        assertEquals(Mmi.Kind.SECRET, Mmi.kind("*#*#4636#*#*"))
        assertEquals("4636", Mmi.secretCode("*#*#4636#*#*"))
        assertEquals(Mmi.Kind.IMEI, Mmi.kind("*#06#"))
        for (c in listOf("*21#", "*#21#", "##002#", "*123#", "#31#")) assertEquals(Mmi.Kind.MMI, Mmi.kind(c), c)
        for (n in listOf("+33639980001", "0639980001", "112", "*31#0639980001")) assertEquals(Mmi.Kind.NONE, Mmi.kind(n), n)
    }

    @Test fun codesNeverGoToWhatsAppAndEmergencyStillWins() {
        val wa = setOf("com.whatsapp")
        assertEquals(DialAction.Cellular("*21#", false), DialPlan.plan("*21#", CallChannel.WHATSAPP, false, true, wa))
        assertEquals(DialAction.SecretCode("4636"), DialPlan.plan("*#*#4636#*#*", CallChannel.CELLULAR, false, true, wa))
        assertEquals(DialAction.DeviceInfo, DialPlan.plan("*#06#", CallChannel.CELLULAR, false, true, wa))
        assertEquals(DialAction.Emergency("112", viaTelecom = true),
            DialPlan.plan("112", CallChannel.CELLULAR, isEmergency = true, canCall = true, installed = wa, defaultDialer = true))
    }

    @Test fun autoRecordRules() {
        val n = "0639980001"
        assertFalse(AutoRecord.should(AutoRecordMode.OFF, n, false, false, emptySet()))
        assertTrue(AutoRecord.should(AutoRecordMode.ALL, n, true, false, emptySet()))
        assertTrue(AutoRecord.should(AutoRecordMode.UNKNOWN, n, false, false, emptySet()))
        assertFalse(AutoRecord.should(AutoRecordMode.UNKNOWN, n, true, false, emptySet()))
        assertTrue(AutoRecord.should(AutoRecordMode.CHOSEN, "+33 6 39 98 00 01", true, false, setOf("639980001")))
        assertFalse(AutoRecord.should(AutoRecordMode.CHOSEN, n, true, false, setOf("639980002")))
        // never an emergency call, whatever the rule
        assertFalse(AutoRecord.should(AutoRecordMode.ALL, "112", false, true, emptySet()))
        assertEquals(AutoRecordMode.OFF, AutoRecordMode.of("nonsense"))
    }

    @Test fun replyTemplates() {
        assertEquals(listOf("Ti richiamo", "In riunione"), ReplyTemplates.clean(listOf(" Ti richiamo ", "", "Ti richiamo", "In riunione")))
        assertEquals(5, ReplyTemplates.clean((1..8).map { "r$it" }).size)
        assertEquals(160, ReplyTemplates.clean(listOf("x".repeat(300))).single().length)
    }
}
