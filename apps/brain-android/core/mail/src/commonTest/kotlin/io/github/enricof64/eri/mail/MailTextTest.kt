// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlin.test.Test
import kotlin.test.assertEquals

class MailTextTest {
    @Test fun removesOverridesIsolatesAndZeroWidthTricks() {
        assertEquals("evil", MailText.clean("‮evil‬"))
        assertEquals("abcde", MailText.clean("a⁦b⁧c⁨d⁩e"))
        assertEquals("paypal", MailText.clean("pay​pal‎‏⁠﻿؜"))
        assertEquals("", MailText.clean("‪‫‭"))
    }

    @Test fun keepsEmojiJoinersAndOrdinaryText() {
        val s = "👨‍👩‍👧 Élodie مرحبا"
        assertEquals(s, MailText.clean(s))
    }

    @Test fun anAddressDisplayIsCleaned() {
        assertEquals("live", MailAddress(name = "‮live‬", addr = "a@example.test").display)
    }
}
