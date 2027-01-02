// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** One deletion of a held set: a file, or a folder with [files] files below it. [side] is `server` (gone here) or `here` (gone on the server). */
@Serializable
data class HeldPath(val path: String = "", val side: String = "", @SerialName("is_dir") val isDir: Boolean = false, val files: Int = 1)

/** The set of deletions the engine holds (`status.json`, `mass_delete`; docs/dev/eri-files-sync.md). The [digest] is what an answer names. */
@Serializable
data class MassDelete(
    val digest: String = "",
    val count: Int = 0,
    @SerialName("on_server") val onServer: Int = 0,
    val here: Int = 0,
    val known: Int = 0,
    val percent: Int = 0,
    val recent: Int = 0,
    val why: String = "",
    val paths: List<HeldPath> = emptyList(),
    val more: Int = 0,
)

/** What became of an answer, as the engine wrote it (`mass_delete_answer`). Only a hint: the exit code of our own `once` decides. */
@Serializable
data class MassDeleteAnswerStatus(val digest: String = "", val action: String = "", val result: String = "")

/** A person's answer to one held set. The digest is the one of the set SHOWN on screen, never one read again at the tap. */
sealed class MassAnswer(val digest: String) {
    class Confirm(digest: String) : MassAnswer(digest)
    class Restore(digest: String) : MassAnswer(digest)

    init { require(isDigest(digest)) { "a digest is 16 hex digits" } }

    /** The one command-line flag of this answer. A bare flag (no digest) cannot be built: the engine refuses it. */
    val flag: String get() = (if (this is Confirm) "--confirm-mass-delete=" else "--restore-mass-delete=") + digest

    companion object {
        private val HEX16 = Regex("[0-9a-f]{16}")
        fun isDigest(s: String) = HEX16.matches(s)
    }
}

/** How an answer ended, told from the exit code of `eri-sync once` (and what it printed when it did not run). */
enum class MassOutcome {
    /** Exit 0 or 2: the pass ran with the answer; the set is no longer held. */
    APPLIED,
    /** Exit 5: a set is held (again); the screen shows what the status holds now. */
    HELD_AGAIN,
    /** Exit 8: the set changed after it was shown; nothing was deleted or restored; show the new set. */
    CHANGED,
    /** Another pass holds the folder: wait and ask again. */
    BUSY,
    /** The volume of the folder went away (exit 7). */
    VOLUME_LOST,
    /** Anything else. */
    FAILED;

    companion object {
        const val EXIT_HELD = 5
        const val EXIT_VOLUME_LOST = 7
        const val EXIT_CHANGED = 8

        fun fromExit(code: Int, output: String = ""): MassOutcome = when (code) {
            0, 2 -> APPLIED
            EXIT_HELD -> HELD_AGAIN
            EXIT_CHANGED -> CHANGED
            EXIT_VOLUME_LOST -> VOLUME_LOST
            1 -> if ("already working" in output) BUSY else FAILED
            else -> FAILED
        }
    }
}

/** How the screen treats a set: pure, so a test checks it without a window. */
object MassDeleteView {
    /** Paths listed at once; the others are one line, "and N more". */
    const val SHOWN = 8

    enum class Side { SERVER, HERE, BOTH }

    /** Who loses the files: the server (they are gone here), this Mac (they are gone on the server), or both. */
    fun side(m: MassDelete): Side = when {
        m.onServer > 0 && m.here > 0 -> Side.BOTH
        m.here > 0 -> Side.HERE
        else -> Side.SERVER
    }

    /** The first paths, and how many more there are: the unlisted ones of the engine (`more`) and the ones this screen leaves out. */
    fun listed(m: MassDelete, shown: Int = SHOWN): Pair<List<HeldPath>, Int> {
        val first = m.paths.take(shown)
        return first to (m.paths.size - first.size) + m.more.coerceAtLeast(0)
    }

    /** The answer that is the safe default (restore: nothing is lost). The screen fills this button and outlines the other. */
    fun recommended(): String = "restore"

    /** A long path cut in the middle so its name and its start stay readable. */
    fun elide(path: String, max: Int = 48): String {
        if (path.length <= max || max < 8) return path
        val tail = max / 2
        val head = max - tail - 1
        return path.take(head) + "…" + path.takeLast(tail)
    }

    /** Is [now] still the set the person was shown? A changed digest drops any half-made confirmation. */
    fun sameSet(shown: MassDelete?, now: MassDelete?): Boolean = shown != null && now != null && shown.digest == now.digest

    /** The set the screen shows: only while the engine says it is held. */
    fun held(s: SyncStatus): MassDelete? = s.massDelete?.takeIf { s.state == "needs_confirmation" && MassAnswer.isDigest(it.digest) }
}

/** The words of the «Confirm / Restore» panel. */
class MassTexts(
    val title: String, val fromServer: String, val fromHere: String, val fromBoth: String, val share: String,
    val why: Map<String, String>, val whyOther: String, val more: String, val folderFiles: String,
    val restore: String, val restoreHint: String, val confirm: String, val confirmHint: String,
    val sureTitle: String, val sureBody: String, val sureDo: String, val sureBack: String,
    val working: String, val applied: String, val changed: String, val heldAgain: String, val busy: String, val failed: String, val volumeLost: String,
    val listLabel: String,
) {
    /** "40 files would be deleted from the server." and its two siblings; [n] is the count the sentence names. */
    fun headline(m: MassDelete): String = when (MassDeleteView.side(m)) {
        MassDeleteView.Side.SERVER -> fromServer.replace("%1", m.count.toString())
        MassDeleteView.Side.HERE -> fromHere.replace("%1", m.count.toString())
        MassDeleteView.Side.BOTH -> fromBoth.replace("%1", m.count.toString()).replace("%2", m.onServer.toString()).replace("%3", m.here.toString())
    }

    fun reason(m: MassDelete): String = why[m.why] ?: whyOther

    companion object {
        val ENGLISH = MassTexts(
            "Syncing stopped", "%1 files would be deleted from the server.", "%1 files would be deleted from this Mac.",
            "%1 files would be deleted: %2 from the server, %3 from this Mac.", "That is %1% of this folder.",
            mapOf(
                "share" to "That is a big part of the folder.", "cap" to "That is a lot of files at once.",
                "window" to "Many files were deleted over the last day.", "resync" to "This folder lost its sync record, so the files look gone.",
            ),
            "This is more than usual.", "and %1 more", "%1 files",
            "Restore the files", "Brings them back. Nothing is lost. This is the safe choice.",
            "Confirm the deletion", "Deletes them for good here.",
            "Delete %1 files?", "%1 files will be deleted. You cannot undo this from here.", "Delete %1 files", "Go back",
            "Working. Please wait.", "Done.", "The list changed. Check the new list.", "Still waiting for your answer.",
            "Busy. Try again in a moment.", "That did not work. Nothing was deleted. Try again.", "The folder's disk went away. Connect it and try again.",
            "Files to delete",
        )
        val ITALIAN = MassTexts(
            "Sincronizzazione ferma", "%1 file verrebbero cancellati dal server.", "%1 file verrebbero cancellati da questo Mac.",
            "%1 file verrebbero cancellati: %2 dal server, %3 da questo Mac.", "È il %1% di questa cartella.",
            mapOf(
                "share" to "È una parte grande della cartella.", "cap" to "Sono molti file in una volta.",
                "window" to "Molti file sono stati cancellati nell'ultimo giorno.", "resync" to "Questa cartella ha perso la sua memoria di sincronizzazione, quindi i file sembrano spariti.",
            ),
            "È più del solito.", "e altri %1", "%1 file",
            "Ripristina i file", "Li riporta indietro. Non si perde nulla. È la scelta sicura.",
            "Conferma la cancellazione", "Li cancella per sempre qui.",
            "Cancellare %1 file?", "%1 file verranno cancellati. Da qui non si può annullare.", "Cancella %1 file", "Indietro",
            "Un momento, sto lavorando.", "Fatto.", "L'elenco è cambiato. Controlla il nuovo elenco.", "Aspetto ancora la tua risposta.",
            "Occupato. Riprova fra poco.", "Non ha funzionato. Non è stato cancellato nulla. Riprova.", "Il disco della cartella non c'è più. Collegalo e riprova.",
            "File da cancellare",
        )
    }
}
