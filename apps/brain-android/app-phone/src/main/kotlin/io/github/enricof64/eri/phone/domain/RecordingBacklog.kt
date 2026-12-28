// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * What to do with the files left in the recordings folder (an upload that failed, a process that died, a recording that ended
 * in an error). Pure: the caller lists the folder and applies the steps. A file is `rec-<startMillis>.aac`; the details a
 * retry needs (number, direction, duration) sit next to it in `rec-<startMillis>.meta` ([RecordingMeta]).
 */
object RecordingBacklog {
    /** A recording older than this is dropped, sent or not: the phone must not keep call audio for ever. */
    const val MAX_AGE_MS = 3L * 24 * 60 * 60 * 1000

    /** A file this young may still be written to or just being sent: left alone. */
    const val SETTLE_MS = 2L * 60 * 1000

    /** Below this size the file holds only a few seconds at most: not worth sending, deleted. */
    const val MIN_BYTES = 12_000L

    enum class Action { RETRY, DELETE, KEEP }

    data class FileInfo(val name: String, val sizeBytes: Long)

    data class Step(val name: String, val action: Action)

    private val AUDIO = Regex("^rec-(\\d{10,})\\.aac$")
    private val META = Regex("^rec-(\\d{10,})\\.meta$")

    fun audioName(startedAtMillis: Long) = "rec-$startedAtMillis.aac"
    fun metaName(startedAtMillis: Long) = "rec-$startedAtMillis.meta"

    fun startedAt(audioName: String): Long? = AUDIO.matchEntire(audioName)?.groupValues?.get(1)?.toLongOrNull()

    /** One audio file. [busyStartedAt] = the recording the app itself is working on right now (never touched). */
    fun decide(startedAtMillis: Long, sizeBytes: Long, hasMeta: Boolean, now: Long, busyStartedAt: Long?): Action {
        if (startedAtMillis == busyStartedAt) return Action.KEEP
        val age = now - startedAtMillis
        return when {
            age < SETTLE_MS -> Action.KEEP
            age > MAX_AGE_MS -> Action.DELETE
            sizeBytes < MIN_BYTES -> Action.DELETE
            // nothing says whose call it was (a file from before the details were kept): never guess, let it age out
            !hasMeta -> Action.KEEP
            else -> Action.RETRY
        }
    }

    /** The steps for a whole folder listing. A `.meta` whose audio is gone is deleted. */
    fun plan(files: List<FileInfo>, now: Long, busyStartedAt: Long?): List<Step> {
        val metas = files.mapNotNull { META.matchEntire(it.name)?.groupValues?.get(1)?.toLongOrNull() }.toSet()
        val audios = files.mapNotNull { startedAt(it.name) }.toSet()
        val steps = ArrayList<Step>()
        for (f in files) {
            val t = startedAt(f.name)
            if (t != null) steps += Step(f.name, decide(t, f.sizeBytes, t in metas, now, busyStartedAt))
            else {
                val m = META.matchEntire(f.name)?.groupValues?.get(1)?.toLongOrNull()
                if (m != null && m !in audios && m != busyStartedAt) steps += Step(f.name, Action.DELETE)
            }
        }
        return steps
    }
}

/** The details of a recording that a retry needs, as `key=value` lines (no JSON library in the phone app for this). */
data class RecordingMeta(val number: String, val outgoing: Boolean, val durationMs: Long, val voipPackage: String? = null) {
    fun encode(): String = buildString {
        append("number=").append(clean(number)).append('\n')
        append("outgoing=").append(outgoing).append('\n')
        append("durationMs=").append(durationMs).append('\n')
        if (voipPackage != null) append("voip=").append(clean(voipPackage)).append('\n')
    }

    companion object {
        private fun clean(s: String) = s.filter { it != '\n' && it != '\r' }

        fun decode(text: String): RecordingMeta? {
            val kv = text.lines().mapNotNull { l -> l.indexOf('=').takeIf { it > 0 }?.let { l.substring(0, it) to l.substring(it + 1) } }.toMap()
            val number = kv["number"] ?: return null
            val outgoing = kv["outgoing"]?.toBooleanStrictOrNull() ?: return null
            val duration = kv["durationMs"]?.toLongOrNull() ?: return null
            return RecordingMeta(number, outgoing, duration, kv["voip"]?.takeIf { it.isNotBlank() })
        }
    }
}
