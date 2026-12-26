// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.offline

import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.Pcm
import kotlinx.coroutines.CancellationException

/**
 * Says a short text with the phone's own voice chain (the same engines, in the same order, as the
 * offline voice session: the downloaded Piper voice first, the system voice as the last resort), so a
 * surface outside the voice session (the lock-screen panel) sounds like the rest of the app instead of
 * opening a second, different engine of its own.
 *
 * One instance per surface; [say] is not re-entrant (a new call stops the previous one first).
 */
class LocalSpeaker(
    private val engines: List<TextToSpeech>,
    private val playback: AudioPlayback,
    private val outputRate: Int = 24_000,
    private val log: (String) -> Unit = {},
) {
    private val failed = mutableSetOf<String>()

    /** The first engine able to speak [lang] and not already failed, or null (text only). */
    fun engineFor(lang: VoiceLang): TextToSpeech? = engines.firstOrNull { it.name !in failed && it.supports(lang) }

    /**
     * Speaks [text] and returns the name of the engine that did it, or null when no voice could
     * (the caller keeps showing the text). An engine that throws before its first audio is skipped
     * (and remembered); one that throws half-way is not retried with another voice.
     */
    suspend fun say(text: String, lang: VoiceLang, onAudioStart: () -> Unit = {}): String? {
        if (text.isBlank()) return null
        while (true) {
            val engine = engineFor(lang) ?: run { log("lock voice: no engine for ${lang.code}, text only"); return null }
            var got = false
            try {
                playback.stop()
                playback.start(outputRate)
                engine.synthesize(text, lang).collect { chunk ->
                    if (chunk.pcm.isEmpty()) return@collect
                    if (!got) { got = true; onAudioStart() }
                    playback.write(Pcm.toBytes(Resample.linear(chunk.pcm, chunk.sampleRate, outputRate)))
                }
                playback.drain()
                return engine.name
            } catch (e: CancellationException) {
                playback.stop()
                throw e
            } catch (e: Exception) {
                log("lock voice: ${engine.name} failed (${e.message})")
                if (got) { playback.stop(); return engine.name }
                failed += engine.name
            }
        }
    }

    fun stop() = playback.stop()

    fun release() = playback.release()
}
