// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.vision

// The single "attach an image to this turn?" rule (P3). Split from Images.kt,
// which lives in :core:model because BrainApi sends the attachments.

/** In che momento del turno l'app decide se allegare un'immagine. */
enum class ImageStage {
    /** Fine del parlato, prima di `audio_end`. */
    VOICE_END,
    /** Turno scritto, prima di `text`. */
    TEXT,
    /** Trascrizione arrivata per un turno a voce partito SENZA immagine. */
    TRANSCRIPT,
}

/** Che immagine allegare. */
enum class ImageChoice { NONE, PENDING, CAMERA, SCREEN }

/** Lo stato «occhi» dell'Assist al momento della decisione. */
data class VisionInputs(
    /** Una foto/immagine scelta dall'utente, in attesa di partire. */
    val hasPending: Boolean = false,
    /** Modalità videochiamata a turni: ogni turno porta il fotogramma corrente. */
    val cameraOn: Boolean = false,
    /** Tasto «Guarda» premuto per il prossimo turno. */
    val lookArmed: Boolean = false,
    /** C'è uno screenshot dell'app sotto e [ScreenGate] lo permette. */
    val screenAvailable: Boolean = false,
)

/**
 * Regola unica per allegare un'immagine a un turno:
 * 1. l'immagine scelta dall'utente (galleria/foto) vince sempre;
 * 2. in videochiamata, il fotogramma della fotocamera;
 * 3. lo screenshot SOLO se richiesto: tasto «Guarda» o frase come «guarda lo schermo» ([LookIntent]).
 *
 * Al passo [ImageStage.TRANSCRIPT] (la frase a voce si conosce solo dopo lo
 * STT del server) si guarda solo la frase: il turno verrà rifatto come testo
 * con lo screenshot.
 */
object VisionPolicy {
    fun choose(stage: ImageStage, text: String?, v: VisionInputs): ImageChoice = when (stage) {
        ImageStage.VOICE_END, ImageStage.TEXT -> when {
            v.hasPending -> ImageChoice.PENDING
            v.cameraOn -> ImageChoice.CAMERA
            v.screenAvailable && (v.lookArmed || (stage == ImageStage.TEXT && LookIntent.matches(text))) -> ImageChoice.SCREEN
            else -> ImageChoice.NONE
        }
        ImageStage.TRANSCRIPT ->
            if (!v.cameraOn && v.screenAvailable && LookIntent.matches(text)) ImageChoice.SCREEN else ImageChoice.NONE
    }
}

/** Ciò che la sessione voce chiede alla piattaforma: un'immagine per questo turno, o niente. */
fun interface TurnImageProvider {
    suspend fun imageFor(stage: ImageStage, text: String?): ImageAttachment?
}
