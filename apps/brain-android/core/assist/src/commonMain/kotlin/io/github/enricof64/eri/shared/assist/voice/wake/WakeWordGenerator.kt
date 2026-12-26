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

/**
 * Length class by the number of pieces of the NAME (without the greeting; a lone `▁` is not counted).
 * SINGLE SOURCE OF TRUTH: the server generator (`brain-assist/assist/voice/wake_word.py`, `CLASSES`,
 * contract in docs/dev/voice-profile.md). This copy is only the offline fallback and must give the
 * same lines: `WakeWordGeneratorTest` pins it to server output for fixed names.
 */
enum class PhraseClass(val params: KwsParams) {
    /** 1-2 pieces («ERI»): exactly the values measured in SPEC §178. */
    SHORT(KwsParams(boost = 3.0, threshold = 0.05)),

    /** 3-4 pieces. Starting point, not measured. */
    MEDIUM(KwsParams(boost = 2.5, threshold = 0.10)),

    /** 5+ pieces. Starting point, not measured. Only this class also listens for the bare name. */
    LONG(KwsParams(boost = 2.0, threshold = 0.15));

    companion object {
        fun of(namePieces: Int): PhraseClass = when {
            namePieces <= 2 -> SHORT
            namePieces <= 4 -> MEDIUM
            else -> LONG
        }
    }
}

enum class WakeVariant { HEY, EHI, BARE }

data class WakePhrase(val variant: WakeVariant, val tokens: List<String>)

/** A generated custom wake word, not yet tuned to anyone's voice. */
data class GeneratedWakeWord(
    /** The name as normalised for the model (upper-case A-Z words). */
    val normalisedName: String,
    /** What the user says and the UI shows, e.g. «Hey Nova». */
    val label: String,
    val phrases: List<WakePhrase>,
    val phraseClass: PhraseClass,
) {
    val defaultParams: KwsParams get() = phraseClass.params

    /** The tag after `@`: the name upper-cased, runs of other characters turned into `_` (as the server does). */
    val tag: String get() = normalisedName.replace(Regex("[^A-Z0-9]+"), "_").trim('_').ifEmpty { "WAKE" }

    fun keywords(params: KwsParams = defaultParams): String =
        phrases.joinToString("\n") { p -> keywordLine(p, params, tag) }

    fun spec(params: KwsParams = defaultParams): WakeWordSpec =
        WakeWordSpec(id = CUSTOM_ID, label = label, keywords = keywords(params))

    companion object {
        const val CUSTOM_ID = "custom"

        fun keywordLine(p: WakePhrase, params: KwsParams, tag: String): String =
            p.tokens.joinToString(" ") + " :" + fmtBoost(params.boost) + " #" + fmtThreshold(params.threshold) + " @" + tag

        /** «3.0», «2.5», «1.75»: as the server writes it. */
        private fun fmtBoost(v: Double): String {
            val h = kotlin.math.round(v * 100).toInt()
            val whole = h / 100
            val frac = h % 100
            return if (frac == 0) "$whole.0" else if (frac % 10 == 0) "$whole.${frac / 10}" else "$whole.${frac.toString().padStart(2, '0')}"
        }

        /** Always two decimals, as the server writes it: «0.05», «0.10». */
        private fun fmtThreshold(v: Double): String {
            val h = kotlin.math.round(v * 100).toInt()
            return "${h / 100}.${(h % 100).toString().padStart(2, '0')}"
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
    /** Client-side guard for ENROLMENT: a 1-2 letter name is not worth a trigger (the server would still spell it). */
    const val MIN_LETTERS = 3
    const val MAX_LETTERS = 20
    /** The server's cap on phrase length. */
    const val MAX_PHRASE_PIECES = 24
    private const val SPACE = "\u2581"

    fun generate(name: String, tokenizer: KwsTokenizer): WakeWordGeneration {
        val text = when (val n = WakeWordText.normalise(name)) {
            is WakeWordText.Result.Bad -> return WakeWordGeneration.Rejected(n.reason)
            is WakeWordText.Result.Ok -> n.text
        }
        val letters = text.count { it != ' ' }
        if (letters < MIN_LETTERS) return WakeWordGeneration.Rejected(WakeWordReject.TOO_SHORT)
        if (letters > MAX_LETTERS) return WakeWordGeneration.Rejected(WakeWordReject.TOO_LONG)

        val nameTokens = tokenizer.encode(text) ?: return WakeWordGeneration.Rejected(WakeWordReject.NOT_TOKENISABLE)
        val cls = PhraseClass.of(nameTokens.count { it != SPACE })
        val phrases = ArrayList<WakePhrase>()
        fun add(v: WakeVariant, phrase: String) {
            val t = tokenizer.encode(phrase) ?: return
            if (t.size <= MAX_PHRASE_PIECES && phrases.none { it.tokens == t }) phrases.add(WakePhrase(v, t))
        }
        add(WakeVariant.HEY, "HEY $text")
        add(WakeVariant.EHI, "EHI $text")
        // A short name alone fires on common words (SPEC §178.2): only the long class listens for it.
        if (cls == PhraseClass.LONG) add(WakeVariant.BARE, text)
        if (phrases.isEmpty()) return WakeWordGeneration.Rejected(WakeWordReject.NOT_TOKENISABLE)
        return WakeWordGeneration.Ok(GeneratedWakeWord(text, "Hey " + display(name), phrases, cls))
    }

    /** The name as the person wrote it, trimmed and with single spaces. */
    private fun display(name: String): String = name.trim().split(' ', '\u00A0').filter { it.isNotEmpty() }.joinToString(" ")
}
