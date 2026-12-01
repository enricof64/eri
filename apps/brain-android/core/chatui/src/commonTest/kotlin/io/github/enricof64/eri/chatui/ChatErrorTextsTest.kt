// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ChatErrorKind
import io.github.enricof64.eri.shared.net.ChatErrorWhat
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ChatErrorTextsTest {
    private val texts = ChatErrorTexts(
        cause = ChatErrorKind.entries.associateWith { "Cause of ${it.name}. Do this." },
        what = ChatErrorWhat.entries.associateWith { "What ${it.name}" },
        lead = "%1\$s: %2\$s",
        code = "(code: %1\$s)",
    )

    @Test fun aSentenceSaysWhatFailedTheCauseAndTheCode() {
        val e = BrainApiException(402, "models.budget_exceeded", "raw english text")
        assertEquals("What SEND: cause of BUDGET. Do this.\n(code: models.budget_exceeded)", texts.text(e, ChatErrorWhat.SEND))
    }

    @Test fun withoutAnActionOnlyTheCauseAndTheCode() {
        assertEquals("Cause of AUTH. Do this.\n(code: auth.invalid)", texts.text(BrainApiException(401, "auth.invalid", "x")))
        assertEquals("Cause of SERVER. Do this.\n(code: HTTP 500)", texts.text(BrainApiException(500, "http_500", "<html>")))
    }

    @Test fun neverTheRawExceptionText() {
        val s = texts.text(BrainApiException(502, "http_502", "<html>Bad gateway at 10.0.0.1</html>"), ChatErrorWhat.LOAD)
        assertTrue("html" !in s && "10.0.0.1" !in s, s)
        assertTrue("Cause of UNKNOWN" in texts.text(IllegalStateException("kotlinx.serialization.SerializationException ...")))
    }

    @Test fun anErrorFrameHasASentenceOnlyForAKnownCode() {
        assertEquals("What SEND: cause of FILE_REJECTED. Do this.\n(code: file.surprise)", texts.frame("file.surprise"))
        assertEquals("What SEND: cause of RESTARTING. Do this.\n(code: server.restarting)", texts.frame("server.restarting"))
        assertNull(texts.frame("zzz.new"))
    }
}
