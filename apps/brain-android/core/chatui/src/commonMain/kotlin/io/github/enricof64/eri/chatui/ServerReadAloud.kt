// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.net.SpeechClip
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.channels.ReceiveChannel
import kotlinx.coroutines.channels.produce
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.supervisorScope
import kotlin.coroutines.resume

/** Audio focus around a read-aloud (the platform's own: Android `AudioManager`); [None] where there is nothing to ask for. */
interface ReadAloudFocus {
    fun acquire()
    fun release()

    object None : ReadAloudFocus {
        override fun acquire() {}
        override fun release() {}
    }
}

/**
 * Cuts what is read aloud into pieces for the server voice. The server renders a piece whole before its first byte (~1 s per
 * sentence), so the FIRST piece is kept short (at most [FIRST_MAX] characters) to make the sound start fast; the rest is merged
 * up to [MAX] characters so that there are few requests. Input is the output of [SpeechText.forServer]: lines and table pipes are kept (a table block stays in one piece), a line without a final stop still ends a sentence.
 */
object SpeechPieces {
    const val FIRST_MAX = 110
    const val MAX = 260

    fun split(text: String): List<String> {
        val sentences = ArrayDeque(sentences(text.trim()))
        if (sentences.isEmpty()) return emptyList()
        val out = mutableListOf<String>()
        val first = sentences.removeFirst()
        if (first.length > FIRST_MAX) {
            val (head, tail) = cut(first, FIRST_MAX)
            out += head
            if (tail.isNotEmpty()) sentences.addFirst(tail)
        } else out += first
        val cur = StringBuilder()
        fun flush() { if (cur.isNotEmpty()) { out += cur.toString(); cur.clear() } }
        while (sentences.isNotEmpty()) {
            var s = sentences.removeFirst()
            while (s.length > MAX) {
                val (head, tail) = cut(s, MAX)
                flush(); out += head; s = tail
            }
            if (s.isEmpty()) continue
            if (cur.isNotEmpty() && cur.length + 1 + s.length > MAX) flush()
            if (cur.isNotEmpty()) cur.append(if (s.startsWith("|") || cur.endsWith("|")) '\n' else ' ')
            cur.append(s)
        }
        flush()
        return out
    }

    /**
     * Sentences: ends at `. ! ? …` followed by a space or the end (so «3.5» and «a.b» stay whole), or at a line end. A run of table
     * rows is ONE segment (lines kept) so that the header travels with its rows.
     */
    private fun sentences(t: String): List<String> {
        val out = mutableListOf<String>()
        val lines = t.split('\n')
        var i = 0
        while (i < lines.size) {
            if (lines[i].trim().startsWith("|")) {
                var j = i
                while (j < lines.size && lines[j].trim().startsWith("|")) j++
                out += lines.subList(i, j).joinToString("\n") { it.trim() }
                i = j
            } else {
                out += lineSentences(lines[i])
                i++
            }
        }
        return out
    }

    private fun lineSentences(t: String): List<String> {
        val out = mutableListOf<String>()
        var start = 0
        for (i in t.indices) {
            val end = t[i] == '.' || t[i] == '!' || t[i] == '?' || t[i] == '…'
            if (end && (i + 1 == t.length || t[i + 1].isWhitespace())) {
                val s = t.substring(start, i + 1).trim()
                if (s.isNotEmpty()) out += s
                start = i + 1
            }
        }
        val rest = t.substring(start).trim()
        if (rest.isNotEmpty()) out += rest
        return out
    }

    /** Cuts [s] (longer than [max]) after the last comma-like mark, else the last space, in the second half of the first [max] characters. */
    private fun cut(s: String, max: Int): Pair<String, String> {
        val half = max / 2
        var at = s.substring(0, max).lastIndexOfAny(charArrayOf('\n', ',', ';', ':', '—', '–', ')')).takeIf { it >= half }?.plus(1)
        if (at == null) at = s.substring(0, max + 1).lastIndexOf(' ').takeIf { it >= half }
        if (at == null) at = max
        return s.substring(0, at).trim() to s.substring(at).trim()
    }
}

/**
 * Read-aloud of one answer in ERI's own voice (the server TTS the live voice chat uses), piece by piece: the first piece is short
 * so playback starts in about a second, the next one is fetched while the current one plays. [fetch] streams a piece as the
 * server renders it (SPEC §853.7) and playback starts on its first clip, not when the whole piece is there. One answer at a
 * time: [toggle] on another answer replaces the current one, [toggle] on the playing one stops it, and [stop] cancels the pending requests and
 * silences the speaker at once. When the server cannot be reached (or does not know the endpoint yet) the rest of the answer is
 * read with [fallback], the system voice of the device.
 */
class ServerReadAloud(
    private val scope: CoroutineScope,
    private val fetch: (String) -> Flow<SpeechClip>,
    private val player: AudioPlayback,
    private val fallback: SpeechOut?,
    private val focus: ReadAloudFocus = ReadAloudFocus.None,
) : ReadAloud {
    private val id = MutableStateFlow<String?>(null)
    private val ph = MutableStateFlow(ReadAloudPhase.IDLE)
    private var job: Job? = null
    private var generation = 0

    override val playing: StateFlow<String?> get() = id
    override val phase: StateFlow<ReadAloudPhase> get() = ph

    override fun toggle(id: String, text: String) {
        if (this.id.value == id) { stop(); return }
        silence()
        val pieces = SpeechPieces.split(SpeechText.forServer(text))
        if (pieces.isEmpty()) return
        val mine = ++generation
        this.id.value = id
        ph.value = ReadAloudPhase.LOADING
        job = scope.launch { run(mine, pieces) }
    }

    override fun stop() {
        if (id.value == null && job == null) return
        silence()
    }

    /** For good: the screen is gone. */
    fun release() {
        stop()
        player.release()
    }

    /** Cancels the pending work, empties the speaker, back to idle. */
    private fun silence() {
        generation++
        job?.cancel(); job = null
        player.stop()
        fallback?.stop()
        id.value = null
        ph.value = ReadAloudPhase.IDLE
        focus.release()
    }

    private suspend fun run(mine: Int, pieces: List<String>) {
        try {
            focus.acquire()
            supervisorScope {
                // One channel per piece, filled by its own request as soon as it is asked for: what arrives while an earlier
                // piece still plays waits here, so the next piece starts the moment the previous one ends.
                val ahead = ArrayDeque<ReceiveChannel<SpeechClip>>()
                var next = 0
                fun fill() {
                    while (ahead.size < LOOKAHEAD && next < pieces.size) {
                        val t = pieces[next++]
                        ahead.addLast(produce(capacity = Channel.UNLIMITED) { fetch(t).collect { send(it) } })
                    }
                }
                fill()
                var i = 0
                while (i < pieces.size) {
                    val ch = ahead.removeFirst()
                    var started = false
                    try {
                        for (clip in ch) {
                            if (mine != generation) { ch.cancel(); ahead.forEach { it.cancel() }; return@supervisorScope }
                            if (!started) {
                                started = true
                                ph.value = ReadAloudPhase.PLAYING
                                player.start(clip.sampleRate)
                            }
                            player.write(clip.pcm)
                        }
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        ahead.forEach { it.cancel() }
                        // a piece cut off in the middle was heard in part: the system voice goes on from the next one
                        val rest = SpeechText.plain(pieces.drop(if (started) i + 1 else i).joinToString("\n"))
                        if (mine == generation && rest.isNotBlank()) speakWithSystem(rest)
                        return@supervisorScope
                    }
                    if (mine != generation) return@supervisorScope
                    fill()
                    i++
                }
                player.drain()
            }
        } finally {
            if (mine == generation) {
                job = null
                id.value = null
                ph.value = ReadAloudPhase.IDLE
                player.stop()
                focus.release()
            }
        }
    }

    private suspend fun speakWithSystem(text: String) {
        val out = fallback ?: return
        ph.value = ReadAloudPhase.PLAYING
        suspendCancellableCoroutine<Unit> { cont ->
            cont.invokeOnCancellation { out.stop() }
            out.speak(text) { if (cont.isActive) cont.resume(Unit) }
        }
    }

    private companion object {
        /** Pieces in flight at once: the one playing and the next (the server renders about one sentence per second). */
        const val LOOKAHEAD = 2
    }
}
