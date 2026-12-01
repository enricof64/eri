// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.voice.ChatTranscriber
import io.github.enricof64.eri.shared.assist.voice.DictationUnavailableException
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/** The Android twin of ComposerDictation: online dictation goes to the server, an unreachable server falls back to the phone's STT. */
class ChatTranscriberTest {
    private class Calls {
        var server = 0
        var local = 0
        var wav: ByteArray? = null
        var lang: String? = null
    }

    private fun transcriber(c: Calls, online: Boolean, server: () -> String = { "dal server" }, local: () -> String? = { "dal telefono" }) =
        ChatTranscriber(
            online = { online },
            server = { wav, lang -> c.server++; c.wav = wav; c.lang = lang; server() },
            local = { _, _ -> c.local++; local() },
            lang = { "it" },
        )

    @Test fun onlineDictationGoesToTheServerAsWav() = runTest {
        val c = Calls()
        assertEquals("dal server", transcriber(c, online = true).transcribe(ShortArray(1600), 16_000))
        assertEquals(1, c.server)
        assertEquals(0, c.local)
        assertEquals("RIFF", c.wav!!.copyOfRange(0, 4).decodeToString())
        assertEquals(44 + 3200, c.wav!!.size)
        assertEquals("it", c.lang)
    }

    @Test fun unreachableServerFallsBackToSecondBrainsLocalStt() = runTest {
        val c = Calls()
        var marked = false
        val t = ChatTranscriber(
            online = { true },
            server = { _, _ -> c.server++; throw BrainApiException(0, "network", "down") },
            local = { _, _ -> c.local++; "dal telefono" },
            onServerUnreachable = { marked = true },
        )
        assertEquals("dal telefono", t.transcribe(ShortArray(16), 16_000))
        assertTrue(marked)
        // offline: the server is not even tried
        val o = Calls()
        assertEquals("dal telefono", transcriber(o, online = false).transcribe(ShortArray(16), 16_000))
        assertEquals(0, o.server)
    }

    @Test fun offlineWithoutLocalSttIsUnavailableAndServerErrorsAreNotHidden() = runTest {
        assertFailsWith<DictationUnavailableException> {
            transcriber(Calls(), online = false, local = { null }).transcribe(ShortArray(16), 16_000)
        }
        val c = Calls()
        assertFailsWith<BrainApiException> {
            transcriber(c, online = true, server = { throw BrainApiException(502, "stt.error", "x") }).transcribe(ShortArray(16), 16_000)
        }
        assertEquals(0, c.local, "a server error is not a reason to use the phone")
    }
}
