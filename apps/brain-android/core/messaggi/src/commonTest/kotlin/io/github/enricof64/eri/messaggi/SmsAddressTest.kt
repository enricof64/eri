// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.sms.SmsAddress
import io.github.enricof64.eri.messaggi.domain.sms.isLocalRoomId
import io.github.enricof64.eri.messaggi.domain.sms.localRoomId
import io.github.enricof64.eri.messaggi.domain.sms.localRoomKey
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SmsAddressTest {
    @Test fun sameFrenchNumberInEveryFormatSharesOneKey() {
        val keys = listOf("+33 6 12 34 56 78", "06 12 34 56 78", "0033612345678", "+33612345678", "0612345678")
            .map { SmsAddress.key(it, "33") }
        assertEquals(1, keys.toSet().size)
        assertEquals("612345678", keys.first())
    }

    @Test fun sameItalianNumberInEveryFormatSharesOneKey() {
        val keys = listOf("+39 333 123 4567", "333 123 4567", "0039 333 1234567", "393331234567", "3331234567")
            .map { SmsAddress.key(it, "39") }
        assertEquals(1, keys.toSet().size)
        assertEquals("331234567", keys.first())
    }

    @Test fun italianNationalMobileIsRecognisedWithItalianRegion() {
        assertEquals("+393331234567", SmsAddress.toE164("333 123 4567", "39"))
        assertEquals("+390212345678", SmsAddress.toE164("02 1234 5678", "39"))
    }

    @Test fun frenchNationalNumberGetsPlus33() {
        assertEquals("+33612345678", SmsAddress.toE164("06 12 34 56 78", "33"))
    }

    @Test fun numbersOfTwoCountriesStayApart() {
        assertNotEquals(SmsAddress.key("+33612345678", "39"), SmsAddress.key("+39333123456", "39"))
    }

    @Test fun shortCodesAreKeptExact() {
        assertEquals("s:38656", SmsAddress.key("38656"))
        assertEquals("s:6868", SmsAddress.key(" 6868 "))
        assertEquals(SmsAddress.Kind.SHORT_CODE, SmsAddress.kind("38656"))
        assertNull(SmsAddress.toE164("38656"))
    }

    @Test fun alphanumericSenderIdIsKeptExactAndCaseSensitive() {
        assertEquals("a:LA POSTE", SmsAddress.key("LA POSTE"))
        assertEquals("a:Amazon", SmsAddress.key(" Amazon "))
        assertNotEquals(SmsAddress.key("Amazon"), SmsAddress.key("AMAZON"))
        assertEquals(SmsAddress.Kind.ALPHA, SmsAddress.kind("Amazon"))
    }

    @Test fun emptyOrBlankHasNoKey() {
        assertNull(SmsAddress.key(null))
        assertNull(SmsAddress.key("  "))
        assertNull(SmsAddress.key("-"))
    }

    @Test fun regionCallingCodes() {
        assertEquals("39", SmsAddress.regionCallingCode("it"))
        assertEquals("33", SmsAddress.regionCallingCode("FR"))
        assertEquals("33", SmsAddress.regionCallingCode(null))
    }

    @Test fun bodyNormalisationCollapsesWhitespaceAndUnifiesUnicode() {
        assertEquals("ciao a tutti", SmsAddress.normalizeBody("  ciao \n a\t tutti "))
        // "é" precomposed vs "e" + combining acute: same text after NFC.
        assertEquals(SmsAddress.normalizeBody("café"), SmsAddress.normalizeBody("café"))
        assertFalse(SmsAddress.normalizeBody("a") == SmsAddress.normalizeBody("b"))
    }

    @Test fun localRoomIds() {
        val id = localRoomId("612345678")
        assertEquals("612345678", localRoomKey(id))
        assertTrue(isLocalRoomId(id))
        assertFalse(isLocalRoomId("!abc:example.org"))
        assertNull(localRoomKey("!abc:example.org"))
    }
}
