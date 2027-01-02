// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive

/** One deletion of a held set: a file, or a folder with [files] files below it. [side]: `server` (gone here) or `here` (gone on the server). */
data class HeldPath(val path: String, val side: String, val isDir: Boolean, val files: Int)

/** The set of deletions the engine holds for a person (`status.mass_delete`). The [digest] is what an answer names. */
data class MassDelete(
    val digest: String,
    val count: Int,
    val onServer: Int,
    val here: Int,
    val percent: Int,
    /** `share`, `cap`, `window`, `resync`, or a word a newer engine adds. */
    val why: String,
    val paths: List<HeldPath>,
    val more: Int,
) {
    companion object {
        /** Reads `mass_delete` of a status object; null when it is absent or has no valid digest (it could not be answered). */
        fun parse(o: JsonObject?): MassDelete? {
            o ?: return null
            fun int(k: String) = o[k]?.jsonPrimitive?.intOrNull ?: 0
            val digest = o["digest"]?.jsonPrimitive?.contentOrNull.orEmpty()
            if (!MassAnswer.isDigest(digest)) return null
            val paths = (o["paths"] as? JsonArray).orEmpty().mapNotNull { it as? JsonObject }.map {
                HeldPath(
                    it["path"]?.jsonPrimitive?.contentOrNull.orEmpty(), it["side"]?.jsonPrimitive?.contentOrNull.orEmpty(),
                    it["is_dir"]?.jsonPrimitive?.booleanOrNull ?: false, it["files"]?.jsonPrimitive?.intOrNull ?: 1,
                )
            }
            return MassDelete(digest, int("count"), int("on_server"), int("here"), int("percent"), o["why"]?.jsonPrimitive?.contentOrNull.orEmpty(), paths, int("more"))
        }
    }
}

/** A person's answer to ONE held set: the digest is the one of the set shown on screen. The old boolean answer does not exist any more. */
sealed class MassAnswer(val digest: String) {
    class Confirm(digest: String) : MassAnswer(digest)
    class Restore(digest: String) : MassAnswer(digest)

    init { require(isDigest(digest)) { "a digest is 16 hex digits" } }

    /** The key of the pass config (`eri_sync.h`) this answer goes into. Exactly one is ever sent. */
    val configKey: String get() = if (this is Confirm) "confirm_mass_delete_digest" else "restore_mass_delete_digest"

    companion object {
        private val HEX16 = Regex("[0-9a-f]{16}")
        fun isDigest(s: String) = HEX16.matches(s)
    }
}

/** How an answering pass ended. */
enum class MassOutcome {
    /** The set is no longer held: the answer was applied (or nothing was held any more). */
    APPLIED,
    /** A set is held (again): the screen shows what the status holds now. */
    HELD_AGAIN,
    /** The set changed after it was shown: nothing was deleted or restored; show the new set. */
    CHANGED,
    /** Another pass is at work: ask again shortly. */
    BUSY,
    FAILED;

    companion object {
        /** From what the pass returned: its own error, the state it ended in, and the engine's word about the answer (`mass_delete_answer.result`). */
        fun of(r: PassResult): MassOutcome = when {
            r.errorCode == "busy" -> BUSY
            r.errorCode != null -> FAILED
            r.answerResult == "stale" -> CHANGED
            r.state == SyncState.NEEDS_CONFIRMATION -> HELD_AGAIN
            r.answerResult == "applied" || r.answerResult == "nothing_held" -> APPLIED
            else -> FAILED
        }
    }
}

/** How the screen treats a set: pure, so a test checks it without a device. */
object MassDeleteView {
    /** Paths listed at once; the others are one line, «and N more». */
    const val SHOWN = 6

    enum class Side { SERVER, HERE, BOTH }

    fun side(m: MassDelete): Side = when {
        m.onServer > 0 && m.here > 0 -> Side.BOTH
        m.here > 0 -> Side.HERE
        else -> Side.SERVER
    }

    /** The first paths, and how many more there are: the ones this screen leaves out plus the ones the engine did not list. */
    fun listed(m: MassDelete, shown: Int = SHOWN): Pair<List<HeldPath>, Int> {
        val first = m.paths.take(shown)
        return first to (m.paths.size - first.size) + m.more.coerceAtLeast(0)
    }

    /** A long path cut in the middle so its name and its start stay readable. */
    fun elide(path: String, max: Int = 40): String {
        if (path.length <= max || max < 8) return path
        val tail = max / 2
        return path.take(max - tail - 1) + "\u2026" + path.takeLast(tail)
    }

    fun sameSet(shown: MassDelete?, now: MassDelete?): Boolean = shown != null && now != null && shown.digest == now.digest
}
