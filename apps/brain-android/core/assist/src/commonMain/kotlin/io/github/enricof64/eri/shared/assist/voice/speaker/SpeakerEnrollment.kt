// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.speaker

/**
 * Enrollment of the owner's voice: guided steps (the same for every language), a reading
 * script per language, and the checks on each recording. Text-independent: the models
 * compare the voice, not the words, so any speech works; a script just makes it easy.
 * (Design: docs/design/2026-12-08-voice-in-noise.md. Only embeddings are kept, never audio.)
 */
data class EnrollmentStep(
    val lang: String,
    val condition: SpeakerCondition,
    /** The text to read (sentences A, B, C), or null for free speech. The instruction text belongs to the UI. */
    val script: List<String>?,
)

object EnrollmentPlan {
    /** Languages with a ready reading script (the server's i18n languages). */
    val SCRIPTED = listOf("it", "en", "fr")

    /** Sentences A, B, C of each script: phonetically varied, nothing personal, ~12 s read together. */
    fun script(lang: String): List<String>? = when (lang) {
        "it" -> listOf(
            "Ciao ERI, sono io. Oggi vorrei sapere se piove a Torino, quanto costa un biglietto per Lione e che cosa devo comprare per la cena: zucchero, aglio, funghi e un bel mazzo di basilico.",
            "Ricordami che giovedì alle quattro e mezza ho un appuntamento con il dottore,",
            "e che i miei figli escono da scuola prima del solito.",
        )
        "en" -> listOf(
            "Hey ERI, it's me. Today I'd like to know whether it will rain in Turin, how much a ticket to Lyon costs, and what to buy for dinner: sugar, garlic, mushrooms and a nice bunch of basil.",
            "Remind me that on Thursday at half past four I have an appointment with the doctor,",
            "and that my children finish school earlier than usual.",
        )
        "fr" -> listOf(
            "Salut ERI, c'est moi. Aujourd'hui je voudrais savoir s'il va pleuvoir à Turin, combien coûte un billet pour Lyon et ce qu'il faut acheter pour le dîner : du sucre, de l'ail, des champignons et un beau bouquet de basilic.",
            "Rappelle-moi que jeudi à seize heures trente j'ai rendez-vous chez le médecin,",
            "et que mes enfants sortent de l'école plus tôt que d'habitude.",
        )
        else -> null
    }

    /**
     * The steps for one language. The FIRST language does all five conditions (about a
     * minute); each additional language does the first three (about 40 s).
     */
    fun steps(lang: String, firstLanguage: Boolean): List<EnrollmentStep> {
        val conds = if (firstLanguage) SpeakerCondition.entries else listOf(SpeakerCondition.NORMAL, SpeakerCondition.QUIET, SpeakerCondition.LOUD)
        val text = script(lang)
        return conds.map { c -> EnrollmentStep(if (text == null) "free" else lang, c, text) }
    }

    /** A step's optional skip: only the noisy one, and only if the person says the room is quiet. */
    fun skippable(step: EnrollmentStep): Boolean = step.condition == SpeakerCondition.NOISY
}

enum class TakeProblem { TOO_SHORT, CLIPPING, NOISY }

/** Verdict on one recorded step; the UI turns [problem] into text. */
data class TakeQuality(val ok: Boolean, val problem: TakeProblem?) {
    companion object {
        const val MIN_VOICED_MS = 8_000
        const val MAX_CLIP_FRACTION = 0.02f
        const val MIN_SNR_DB = 15.0

        /**
         * [voicedMs]: voice found by the VAD. [clipFraction]: share of samples at full scale.
         * [snrDb]: level of voiced frames over the level of the rest (null = unknown).
         * The noisy step expects a lower SNR, so the SNR check does not apply there.
         */
        fun evaluate(voicedMs: Int, clipFraction: Float, snrDb: Double?, noisyStep: Boolean): TakeQuality = when {
            voicedMs < MIN_VOICED_MS -> TakeQuality(false, TakeProblem.TOO_SHORT)
            clipFraction > MAX_CLIP_FRACTION -> TakeQuality(false, TakeProblem.CLIPPING)
            !noisyStep && snrDb != null && snrDb < MIN_SNR_DB -> TakeQuality(false, TakeProblem.NOISY)
            else -> TakeQuality(true, null)
        }
    }
}

/** Turns the windows' embeddings of ONE recorded step into the centroid to keep. */
object EnrollmentMath {
    /** Mean of the normalised window embeddings, normalised. Null if there are none. */
    fun centroid(embeddings: List<FloatArray>): FloatArray? {
        if (embeddings.isEmpty()) return null
        return SpeakerMath.normalize(SpeakerMath.mean(embeddings.map { SpeakerMath.normalize(it) }))
    }

    /** Mean cosine of the windows to the centroid: low = the take mixes voices or is mostly noise. */
    fun coherence(embeddings: List<FloatArray>, centroid: FloatArray): Float =
        if (embeddings.isEmpty()) 0f else embeddings.map { SpeakerMath.cosine(it, centroid) }.average().toFloat()

    const val MIN_COHERENCE = 0.5f
}
