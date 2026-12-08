// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.speaker

/** One recorded test session on the phone: [stamp] is `YYYYMMDD-HHMMSS`; [uploaded] after a successful send. */
data class TestSession(val stamp: String, val wavBytes: Long, val logBytes: Long, val uploaded: Boolean)

/**
 * File naming and bookkeeping of the voice test sessions (SPEC §850.7). The names are the ones the server
 * accepts, and only those: `voce-<stamp>.wav`, `voce-<stamp>.log.txt` (and a local `voce-<stamp>.uploaded` marker
 * that is never sent).
 */
object TestSessions {
    /** The server deletes after the same time (`VOICE_TEST_RETENTION_DAYS`, default 30). */
    const val RETENTION_DAYS = 30

    data class Entry(val name: String, val bytes: Long)

    private val WAV = Regex("^voce-(\\d{8}-\\d{6})\\.wav$")
    private val LOG = Regex("^voce-(\\d{8}-\\d{6})\\.log\\.txt$")
    private val DONE = Regex("^voce-(\\d{8}-\\d{6})\\.uploaded$")

    fun wavName(stamp: String) = "voce-$stamp.wav"
    fun logName(stamp: String) = "voce-$stamp.log.txt"
    fun uploadedMarker(stamp: String) = "voce-$stamp.uploaded"

    /** Log first (small, so a failure comes early), then the audio. */
    fun filesOf(stamp: String): List<String> = listOf(logName(stamp), wavName(stamp))

    /** Newest first. A session needs its audio: a lone log or marker is not listed. */
    fun scan(entries: List<Entry>): List<TestSession> {
        val wav = HashMap<String, Long>(); val log = HashMap<String, Long>(); val done = HashSet<String>()
        for (e in entries) {
            WAV.matchEntire(e.name)?.let { wav[it.groupValues[1]] = e.bytes }
            LOG.matchEntire(e.name)?.let { log[it.groupValues[1]] = e.bytes }
            DONE.matchEntire(e.name)?.let { done += it.groupValues[1] }
        }
        return wav.keys.sortedDescending().map { TestSession(it, wav.getValue(it), log[it] ?: 0L, it in done) }
    }

    /** Oldest first: what still has to go to the server. */
    fun pending(sessions: List<TestSession>): List<TestSession> = sessions.filter { !it.uploaded }.sortedBy { it.stamp }

    /** `20261208-203000` → `2026-12-08 20:30:00`; anything else comes back as is. */
    fun pretty(stamp: String): String {
        val m = Regex("^(\\d{4})(\\d{2})(\\d{2})-(\\d{2})(\\d{2})(\\d{2})$").matchEntire(stamp) ?: return stamp
        val (y, mo, d, h, mi, s) = m.destructured
        return "$y-$mo-$d $h:$mi:$s"
    }
}
