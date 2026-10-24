package io.github.enricof64.eri.shared.assist.car

import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.string
import io.github.enricof64.eri.shared.model.DeviceAction

/**
 * P6 «ERI in auto»: ciò che lo schermo dell'auto mostra, ricavato dallo stato
 * della sessione voce comune. Funzione pura: la UI (template della Car App
 * Library) la disegna e basta.
 *
 * I template dell'auto contano i «passi»: un nuovo template con titoli diversi
 * è un passo, uno con gli stessi titoli e solo testi diversi è un aggiornamento
 * gratuito. Per questo lo stato va nei TESTI delle righe, mai nei titoli.
 */
enum class CarPhase { READY, CONNECTING, LISTENING, THINKING, SPEAKING, CONFIRMING, ERROR }

data class CarView(
    val phase: CarPhase,
    /** Riga di stato breve: «Ti ascolto», «Penso…», «Parlo». */
    val status: String,
    /** Ultima risposta di ERI, accorciata per l'auto (vuota se non ce n'è). */
    val answer: String,
    /** Ciò che ERI ha capito, accorciato. */
    val heard: String,
    /** Il microfono si può usare (permesso concesso, cattura disponibile). */
    val micAvailable: Boolean,
)

object CarDisplay {
    /** Limite pratico di una riga di testo nei template (oltre, l'host tronca comunque). */
    const val MAX_ROW_TEXT = 120

    fun phaseOf(p: VoicePhase): CarPhase = when (p) {
        VoicePhase.IDLE -> CarPhase.READY
        VoicePhase.CONNECTING -> CarPhase.CONNECTING
        VoicePhase.LISTENING, VoicePhase.HEARING -> CarPhase.LISTENING
        VoicePhase.THINKING -> CarPhase.THINKING
        VoicePhase.SPEAKING -> CarPhase.SPEAKING
        VoicePhase.CONFIRMING -> CarPhase.CONFIRMING
        VoicePhase.ERROR -> CarPhase.ERROR
    }

    fun label(phase: CarPhase): String = when (phase) {
        CarPhase.READY -> "Pronta"
        CarPhase.CONNECTING -> "Mi collego…"
        CarPhase.LISTENING -> "Ti ascolto"
        CarPhase.THINKING -> "Penso…"
        CarPhase.SPEAKING -> "Parlo"
        CarPhase.CONFIRMING -> "Aspetto la conferma"
        CarPhase.ERROR -> "Non raggiungibile"
    }

    fun view(s: VoiceState): CarView {
        val phase = phaseOf(s.phase)
        val status = when {
            phase == CarPhase.ERROR -> label(phase) + (s.error?.let { ": " + shorten(it, 60) } ?: "")
            !s.micAvailable && phase == CarPhase.READY -> "Microfono non disponibile"
            phase == CarPhase.THINKING && !s.status.isNullOrBlank() -> shorten(s.status, 60)
            else -> label(phase)
        }
        return CarView(phase, status, shorten(s.answer, MAX_ROW_TEXT), shorten(s.transcript, 80), s.micAvailable)
    }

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

/** Quale focus audio chiedere in auto (vedi CarAudioFocus in androidApp). */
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
