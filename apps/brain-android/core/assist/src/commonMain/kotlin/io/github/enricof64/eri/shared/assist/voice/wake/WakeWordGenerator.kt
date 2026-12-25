// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

import io.github.enricof64.eri.shared.assist.voice.offline.WakeWordSpec

/** Why a name cannot be a wake word. The UI maps each to a message (IT+EN). */
enum class WakeWordReject { EMPTY, TOO_SHORT, TOO_LONG, DIGITS, UNSUPPORTED_CHARS, NOT_TOKENISABLE }

/** Trigger strength of a keyword line: `:boost` and `#threshold` of the sherpa-onnx KWS. */
data class KwsParams(val boost: Double, val threshold: Double) {
    /** Higher = triggers more easily (more hits, more false alarms). Used to order the tuning search. */
    val looseness: Double get() = boost / MAX_BOOST + (MAX_THRESHOLD - threshold) / (MAX_THRESHOLD - MIN_THRESHOLD)

    companion object {
        // Safe bounds for anything tuned on a user's voice: outside them false alarms or deafness are likely.
        const val MIN_BOOST = 1.5
        const val MAX_BOOST = 4.0
        const val MIN_THRESHOLD = 0.03
        const val MAX_THRESHOLD = 0.30
    }
}

/** Which family a phrase belongs to, by how many BPE tokens it has (more tokens = more evidence to hear). */
enum class PhraseClass(val params: KwsParams) {
    /** 4-5 tokens («Hey ERI»): exactly the values measured in SPEC §178. */
    COMPACT(KwsParams(boost = 3.0, threshold = 0.05)),

    /** 6-8 tokens: each token adds its boost, so less per token. Starting point, to be confirmed in the field. */
    MEDIUM(KwsParams(boost = 2.5, threshold = 0.08)),

    /** 9+ tokens. Same remark as [MEDIUM]. */
    LONG(KwsParams(boost = 2.0, threshold = 0.10));

    companion object {
        fun of(tokens: Int): PhraseClass = when {
            tokens <= 5 -> COMPACT
            tokens <= 8 -> MEDIUM
            else -> LONG
        }
    }
}

enum class WakeVariant(val tag: String) { HEY("HEY"), EHI("EHI"), BARE("BARE") }

data class WakePhrase(val variant: WakeVariant, val tokens: List<String>) {
    val phraseClass: PhraseClass get() = PhraseClass.of(tokens.size)
}

/** A generated custom wake word, not yet tuned to anyone's voice. */
data class GeneratedWakeWord(
    /** The name as normalised for the model (upper-case A-Z words). */
    val normalisedName: String,
    /** What the user says and the UI shows, e.g. «Hey Nova». */
    val label: String,
    val phrases: List<WakePhrase>,
) {
    /** The class of the whole word: that of its shortest phrase (the one most prone to false alarms). */
    val defaultParams: KwsParams get() = phrases.minBy { it.tokens.size }.phraseClass.params

    fun keywords(params: KwsParams = defaultParams): String =
        phrases.joinToString("\n") { p -> keywordLine(p, params) }

    fun spec(params: KwsParams = defaultParams): WakeWordSpec =
        WakeWordSpec(id = CUSTOM_ID, label = label, keywords = keywords(params))

    companion object {
        const val CUSTOM_ID = "custom"

        fun keywordLine(p: WakePhrase, params: KwsParams): String =
            p.tokens.joinToString(" ") + " :" + fmt(params.boost) + " #" + fmt(params.threshold) + " @CUSTOM_" + p.variant.tag

        /** 1 or 2 decimals, no locale: «3.0», «0.05». */
        private fun fmt(v: Double): String {
            val hundredths = kotlin.math.round(v * 100).toInt()
            val whole = hundredths / 100
            val frac = hundredths % 100
            return if (frac % 10 == 0) "$whole.${frac / 10}" else "$whole.${frac.toString().padStart(2, '0')}"
        }
    }
}

sealed interface WakeWordGeneration {
    data class Ok(val word: GeneratedWakeWord) : WakeWordGeneration
    data class Rejected(val reason: WakeWordReject) : WakeWordGeneration
}

/**
 * Builds the keyword lines for a person's assistant name, on the device, from the BPE vocabulary of the KWS
 * pack. Variants: «Hey {name}», «Ehi {name}» and, only for long names, «{name}» alone — a short name alone
 * fires on any conversation that mentions it (SPEC §178: «ERI» alone is rejected for that reason).
 * Names too short to be told from speech are refused with a reason instead of producing a trigger that
 * would fire all day.
 */
object WakeWordGenerator {
    const val MIN_LETTERS = 3
    const val MAX_LETTERS = 20
    /** A name alone (no greeting) is only offered from this many letters and tokens up. */
    const val BARE_MIN_LETTERS = 7
    const val BARE_MIN_TOKENS = 3
    /** Even with the greeting, a phrase must have at least this many tokens (the measured «Hey ERI» has 4). */
    const val MIN_PHRASE_TOKENS = 4

    fun generate(name: String, tokenizer: KwsTokenizer): WakeWordGeneration {
        val text = when (val n = WakeWordText.normalise(name)) {
            is WakeWordText.Result.Bad -> return WakeWordGeneration.Rejected(n.reason)
            is WakeWordText.Result.Ok -> n.text
        }
        val letters = text.count { it != ' ' }
        if (letters < MIN_LETTERS) return WakeWordGeneration.Rejected(WakeWordReject.TOO_SHORT)
        if (letters > MAX_LETTERS) return WakeWordGeneration.Rejected(WakeWordReject.TOO_LONG)

        val nameTokens = tokenizer.encode(text) ?: return WakeWordGeneration.Rejected(WakeWordReject.NOT_TOKENISABLE)
        val hey = tokenizer.encode("HEY $text") ?: return WakeWordGeneration.Rejected(WakeWordReject.NOT_TOKENISABLE)
        val ehi = tokenizer.encode("EHI $text")
        val phrases = ArrayList<WakePhrase>()
        phrases.add(WakePhrase(WakeVariant.HEY, hey))
        // «Ehi» is not an English word: its pieces come out as letters, which is what the model hears anyway.
        if (ehi != null && ehi != hey) phrases.add(WakePhrase(WakeVariant.EHI, ehi))
        if (letters >= BARE_MIN_LETTERS && nameTokens.size >= BARE_MIN_TOKENS) phrases.add(WakePhrase(WakeVariant.BARE, nameTokens))

        if (phrases.any { it.tokens.size < MIN_PHRASE_TOKENS }) return WakeWordGeneration.Rejected(WakeWordReject.TOO_SHORT)
        return WakeWordGeneration.Ok(GeneratedWakeWord(text, "Hey " + display(name), phrases))
    }

    /** The name as the person wrote it, trimmed and with single spaces. */
    private fun display(name: String): String = name.trim().split(' ', ' ').filter { it.isNotEmpty() }.joinToString(" ")
}
