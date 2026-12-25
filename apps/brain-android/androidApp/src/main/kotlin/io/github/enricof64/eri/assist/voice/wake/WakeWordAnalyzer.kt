// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.wake

import io.github.enricof64.eri.assist.voice.offline.SherpaWakeWord
import io.github.enricof64.eri.assist.voice.offline.VoicePackStore
import io.github.enricof64.eri.shared.assist.voice.wake.GeneratedWakeWord
import io.github.enricof64.eri.shared.assist.voice.wake.KwsParams
import io.github.enricof64.eri.shared.assist.voice.wake.TuneResult
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordTuner

/**
 * Runs the real KWS over the recorded takes (offline, in memory) with each candidate setting of
 * [WakeWordTuner]. One spotter per candidate is built from the generated keyword lines and reused for the
 * three takes, then released. The lead-in of each take (noise before the voice) is the control audio.
 */
class WakeWordAnalyzer(private val store: VoicePackStore) {
    private val tail = ShortArray(16_000 / 2) // half a second of silence so the last token is decoded

    fun analyse(word: GeneratedWakeWord, takes: List<WakeTake>): TuneResult {
        require(takes.isNotEmpty())
        val cache = HashMap<KwsParams, Result>()
        fun run(p: KwsParams): Result = cache.getOrPut(p) {
            val kws = SherpaWakeWord(store) { word.keywords(p) }
            try {
                Result(
                    hears = takes.map { feed(kws, it.pcm) },
                    // the first 0.25 s of each take: the room before the person speaks
                    fires = takes.any { t -> feed(kws, t.pcm.copyOfRange(0, minOf(t.pcm.size, 4_096))) },
                )
            } finally { kws.release() }
        }
        return WakeWordTuner.tune(word.defaultParams, takes.size, hears = { p, i -> run(p).hears[i] }, fires = { p -> run(p).fires })
    }

    private class Result(val hears: List<Boolean>, val fires: Boolean)

    private fun feed(kws: SherpaWakeWord, pcm: ShortArray): Boolean {
        kws.reset()
        val all = pcm + tail
        var i = 0
        while (i + 512 <= all.size) {
            if (kws.accept(all.copyOfRange(i, i + 512))) return true
            i += 512
        }
        return false
    }
}
