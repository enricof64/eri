// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.urlEncode
import java.net.URLEncoder
import kotlin.test.Test
import kotlin.test.assertEquals

/** `urlEncode` replaced `java.net.URLEncoder.encode(s, "UTF-8")` in `MatrixApi` (SPEC 532): same output, byte for byte. */
class UrlEncodingTest {
    private fun same(s: String) = assertEquals(URLEncoder.encode(s, "UTF-8"), urlEncode(s), "for «$s»")

    @Test fun matrixIdentifiers() {
        listOf(
            "!AbCdEf:example.org", "@alice:example.org", "#room:example.org", "\$eventId+/=_-", "mxc://example.org/AbC123",
            "m.room.message", "u.eri.archived", "geo:45.1,7.6;u=20", "https://example.org/a b?c=d&e=f#g", "~tilde*star-dash_under.dot",
        ).forEach(::same)
    }

    @Test fun textAndEmoji() {
        listOf("", " ", "à é ì ò ù", "caffè latte", "日本語", "🙂 smile", "a\nb\tc", "100% sure", "a+b=c", "😀😀").forEach(::same)
    }

    @Test fun everyBmpCharacter() {
        for (c in 0..0xFFFF) {
            if (c in 0xD800..0xDFFF) continue // a lone surrogate has no UTF-8: both sides give «?», not worth pinning
            same(c.toChar().toString())
        }
    }

    @Test fun surrogatePairs() {
        for (cp in listOf(0x10000, 0x1F600, 0x1F9D1, 0x10FFFF)) same(String(Character.toChars(cp)))
    }
}
