// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

import io.github.enricof64.eri.shared.assist.car.VoiceConfirmation
import io.github.enricof64.eri.shared.assist.car.YesNo

/**
 * The assistant pill answers a confirmation card by voice (SPEC §82): ERI
 * says the question («Mando a Bob: test. Confermi?»), listens right after,
 * and «sì / conferma / manda» runs the action, «no / annulla / lascia stare»
 * drops it, «cambia il testo in …» edits an SMS and asks again. The buttons
 * stay: nothing here is the only way to decide, and in doubt nothing runs.
 */
interface VoiceConfirmPort {
    /** Says [text] aloud with the phone's own voice; returns once said (or when it cannot be said). */
    suspend fun say(text: String)

    /** The words in [wav] (16 kHz mono WAV), most likely first; empty = nothing understood, or no server. */
    suspend fun transcribe(wav: ByteArray): List<String>
}

/** What a spoken answer to «Confermi?» means. */
sealed interface ConfirmReply {
    data object Yes : ConfirmReply
    data object No : ConfirmReply
    /** «cambia il testo in …»: the new text of the editable argument (the SMS). */
    data class Edit(val text: String) : ConfirmReply
    data object Unknown : ConfirmReply
}

/** Pure rules (unit-tested): the shared yes/no parser of the car, plus the text edit. */
object ConfirmReplies {
    private val EDIT = listOf(
        // it: «cambia il testo in …», «modifica il messaggio: …», «cambia in …», «scrivi invece …»
        Regex("^(?:cambia|modifica|correggi)(?:\\s+(?:il|lo))?(?:\\s+(?:testo|messaggio|sms))?\\s*(?:in|con|:)\\s+(.+)$", RegexOption.IGNORE_CASE),
        Regex("^(?:scrivi|metti)\\s+(?:invece|piuttosto)\\s*:?\\s+(.+)$", RegexOption.IGNORE_CASE),
        // en: «change the text to …»
        Regex("^change(?:\\s+the)?(?:\\s+(?:text|message))?\\s+to\\s+(.+)$", RegexOption.IGNORE_CASE),
        // fr: «change le texte en …», «remplace le message par …»
        Regex("^(?:change|remplace|modifie)(?:\\s+le)?(?:\\s+(?:texte|message))?\\s+(?:en|par|:)\\s+(.+)$", RegexOption.IGNORE_CASE),
    )

    /**
     * The first clear meaning among the recogniser's alternatives. An edit is
     * read only when the action has an editable text ([editable]); an edit to
     * an empty text is not one.
     */
    fun parse(heard: List<String>, editable: Boolean): ConfirmReply {
        if (editable) {
            for (h in heard) {
                val t = h.trim().trimEnd('.', '!')
                for (re in EDIT) {
                    val m = re.find(t) ?: continue
                    val text = m.groupValues[1].trim().trim('«', '»', '"', '\'').trim()
                    if (text.isNotEmpty()) return ConfirmReply.Edit(text)
                }
            }
        }
        return when (VoiceConfirmation.parseBest(heard)) {
            YesNo.YES -> ConfirmReply.Yes
            YesNo.NO -> ConfirmReply.No
            YesNo.UNKNOWN -> ConfirmReply.Unknown
        }
    }

    /** «Non ho capito…»: what ERI says after an answer it could not read. */
    const val RETRY = "Non ho capito. Sì o no?"
}
