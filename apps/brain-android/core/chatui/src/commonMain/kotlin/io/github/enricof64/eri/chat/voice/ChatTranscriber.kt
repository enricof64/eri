// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.voice

import io.github.enricof64.eri.shared.assist.voice.DictationUnavailableException
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.net.BrainApiException

/**
 * Where a dictation is transcribed: the server's STT (`POST /v1/app/transcribe`,
 * whisper on the GPU like the voice Assist) whenever it is reachable; offline,
 * or when the server cannot be reached, Second Brain's on-device STT through
 * its LocalBrainService. Never the system recogniser.
 */
class ChatTranscriber(
    private val online: () -> Boolean,
    /** WAV in, text out (the real one: [io.github.enricof64.eri.shared.net.TranscribeApi]). */
    private val server: suspend (wav: ByteArray, lang: String?) -> String,
    /** PCM16 16 kHz in, text out; null = no on-device STT ([io.github.enricof64.eri.chat.offline.LocalBrain.transcribe]). */
    private val local: suspend (pcm: ShortArray, lang: String?) -> String?,
    private val lang: () -> String? = { null },
    /** The server was found unreachable: the shared reachability backs off from it. */
    private val onServerUnreachable: () -> Unit = {},
) {
    suspend fun transcribe(pcm: ShortArray, sampleRate: Int): String {
        if (online()) {
            try {
                return server(Pcm.toWav(pcm, sampleRate), lang())
            } catch (e: BrainApiException) {
                if (!e.isNetwork) throw e
                onServerUnreachable()
            }
        }
        return local(pcm, lang()) ?: throw DictationUnavailableException()
    }
}
