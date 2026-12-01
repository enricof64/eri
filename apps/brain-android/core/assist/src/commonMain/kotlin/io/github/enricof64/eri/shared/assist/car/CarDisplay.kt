// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.car

import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.string
import io.github.enricof64.eri.shared.model.DeviceAction

/**
 * Car text helpers (ERI Chat in Android Auto, SPEC §170/§172): rows are short,
 * confirmations are spoken and shown. Pure functions.
 */
object CarDisplay {
    /** Limite pratico di una riga di testo nei template (oltre, l'host tronca comunque). */
    const val MAX_ROW_TEXT = 120

    /**
     * Accorcia per l'auto: spazi compattati, simboli di markdown tolti, taglio
     * sull'ultima parola intera con «…». Al volante si legge mezza riga, non un paragrafo.
     */
    fun shorten(text: String?, max: Int = MAX_ROW_TEXT): String {
        if (text.isNullOrBlank()) return ""
        val clean = text.replace(Regex("[*_`#>]+"), "").replace(Regex("\\s+"), " ").trim()
        if (clean.length <= max) return clean
        val cut = clean.substring(0, max - 1)
        val space = cut.lastIndexOf(' ')
        val base = if (space >= max / 2) cut.substring(0, space) else cut
        return base.trimEnd(',', ';', ':', '.', ' ') + "…"
    }

    /**
     * La domanda di conferma detta ad alta voce e mostrata sull'auto:
     * «Mando a Bob: arrivo. Confermi?», «Chiamo Bob. Confermi?».
     * Gli argomenti sono quelli PREPARATI dal Device Agent (nome risolto in rubrica).
     */
    fun confirmQuestion(action: DeviceAction, maxText: Int = 160): String {
        val name = action.args.string("name") ?: action.args.string("to")
        // SPEC §82: a contact with several numbers — the phone picked one, and says which
        val label = action.args.string("number_label")?.trim()?.lowercase()?.takeIf { it.isNotEmpty() }
        val many = (action.args.string("numbers_count")?.toIntOrNull() ?: 1) > 1
        val who = if (name != null && label != null && many) "$name, numero $label" else name
        return when (action.name) {
            PhoneTools.SEND_SMS.name -> {
                val body = shorten(action.args.string("text"), maxText).trimEnd('.', '!', '?', '…')
                "Mando a ${who ?: "?"}: $body. Confermi?"
            }
            PhoneTools.CALL.name -> "Chiamo ${who ?: "?"}. Confermi?"
            else -> {
                val base = action.confirmText?.trim()?.trimEnd('?', '.')?.takeIf { it.isNotEmpty() } ?: "Eseguo ${action.name}"
                "${shorten(base, maxText)}. Confermi?"
            }
        }
    }
}

/** Quale focus audio chiedere in auto (vedi CarAudioFocus in core:assist). */
enum class FocusNeed { NONE, EXCLUSIVE, DUCK }

object CarFocusPolicy {
    /**
     * Microfono aperto → focus transitorio ESCLUSIVO (la musica si ferma: lo
     * chiede la documentazione di CarAudioRecord e serve allo STT). Solo ERI
     * che parla (turno scritto, azione rapida) → transitorio con abbassamento
     * della musica. A conversazione ferma → si rilascia e la musica riprende.
     */
    fun need(phase: VoicePhase, micOpen: Boolean): FocusNeed = when {
        micOpen -> FocusNeed.EXCLUSIVE
        phase == VoicePhase.SPEAKING || phase == VoicePhase.THINKING || phase == VoicePhase.CONFIRMING -> FocusNeed.DUCK
        else -> FocusNeed.NONE
    }
}
