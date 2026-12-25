// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.wake

import io.github.enricof64.eri.shared.assist.voice.wake.GeneratedWakeWord
import io.github.enricof64.eri.shared.assist.voice.wake.KwsParams
import io.github.enricof64.eri.shared.assist.voice.wake.PhraseClass
import io.github.enricof64.eri.shared.assist.voice.wake.WakeVariant
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordGeneration
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordGenerator
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordReject
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordText
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class WakeWordGeneratorTest {
    private val v = WakeFixtures.vocab

    private fun ok(name: String) = (WakeWordGenerator.generate(name, v) as WakeWordGeneration.Ok).word
    private fun reason(name: String) = (WakeWordGenerator.generate(name, v) as WakeWordGeneration.Rejected).reason

    // --- tokenisation: the unigram segmentation matches the pack's reference lines ---

    @Test fun parsesTheProtobufAndSkipsWhatItDoesNotKnow() {
        assertEquals(56, v.size)
    }

    @Test fun segmentationMatchesThePacksOwnKeywordLines() {
        assertEquals(listOf("▁HE", "LL", "O", "▁WORLD"), v.encode("HELLO WORLD"))
        assertEquals(listOf("▁HE", "Y", "▁S", "I", "RI"), v.encode("HEY SIRI"))
        assertEquals(listOf("▁ME", "R", "RY", "▁", "CH", "R", "IST", "MA", "S"), v.encode("MERRY CHRISTMAS"))
    }

    @Test fun segmentationReproducesTheHandCheckedEriLines() {
        assertEquals(listOf("▁HE", "Y", "▁E", "RI"), v.encode("HEY ERI"))
        assertEquals(listOf("▁E", "H", "I", "▁E", "RI"), v.encode("EHI ERI"))
    }

    @Test fun anUnknownCharacterCannotBeTokenised() {
        assertNull(v.encode("HEY ÆON"))
        assertNull(v.encode(""))
    }

    @Test fun aBrokenModelIsRefused() {
        assertFailsWith<IllegalArgumentException> { io.github.enricof64.eri.shared.assist.voice.wake.SentencePieceVocab.parse(byteArrayOf(0x0a, 0x7f, 1)) }
        assertFailsWith<IllegalArgumentException> { io.github.enricof64.eri.shared.assist.voice.wake.SentencePieceVocab.parse(ByteArray(0)) }
    }

    // --- text normalisation ---

    @Test fun accentsFoldHyphensSplitApostrophesVanish() {
        assertEquals("ZOE", (WakeWordText.normalise("Zoë") as WakeWordText.Result.Ok).text)
        assertEquals("MARIE CLAIRE", (WakeWordText.normalise("Marie-Claire") as WakeWordText.Result.Ok).text)
        assertEquals("DARTAGNAN", (WakeWordText.normalise("D’Artagnan") as WakeWordText.Result.Ok).text)
        assertEquals("ASTRID", (WakeWordText.normalise("  astrid ") as WakeWordText.Result.Ok).text)
    }

    @Test fun digitsAndOtherScriptsAreRefusedWithAReason() {
        assertEquals(WakeWordReject.DIGITS, reason("R2D2"))
        assertEquals(WakeWordReject.UNSUPPORTED_CHARS, reason("Лунa"))
        assertEquals(WakeWordReject.EMPTY, reason("   "))
    }

    // --- generator ---

    @Test fun greetingVariantsAreGeneratedForAnInventedName() {
        val w = ok("Nova")
        assertEquals("Hey Nova", w.label)
        assertEquals(listOf(WakeVariant.HEY, WakeVariant.EHI), w.phrases.map { it.variant })
        assertEquals(
            "▁HE Y ▁NO V A :3.0 #0.05 @CUSTOM_HEY\n▁E H I ▁NO V A :3.0 #0.05 @CUSTOM_EHI",
            w.keywords(),
        )
    }

    @Test fun theGeneratorReproducesTheMeasuredEriLineExactly() {
        // «Hey ERI» is 4 tokens: same class, same boost and threshold as SPEC §178
        val line = ok("ERI").keywords().lines().first()
        assertEquals("▁HE Y ▁E RI :3.0 #0.05 @CUSTOM_HEY", line)
    }

    @Test fun everyLineIsAWellFormedSherpaKeywordWithAGreetingOrALongName() {
        val re = Regex("""^▁\S+( \S+)* :\d+(\.\d+)? #0\.\d+ @[A-Z_]+$""")
        for (n in listOf("Nova", "Luna", "Eva", "Astrid", "Alexandria", "Marie-Claire", "Zephyr")) {
            val w = ok(n)
            w.keywords().lines().forEach { assertTrue(re.matches(it), "malformed for $n: «$it»") }
            w.phrases.forEach { assertTrue(it.tokens.size >= WakeWordGenerator.MIN_PHRASE_TOKENS, "$n ${it.variant}") }
        }
    }

    @Test fun aShortNameIsNeverOfferedAloneButALongOneIs() {
        assertTrue(ok("Astrid").phrases.none { it.variant == WakeVariant.BARE }) // 6 letters
        val long = ok("Alexandria")
        assertTrue(long.phrases.any { it.variant == WakeVariant.BARE })
        assertTrue(long.keywords().lines().all { it.startsWith("▁") })
    }

    @Test fun boostAndThresholdFollowThePhraseLengthClass() {
        assertEquals(PhraseClass.COMPACT, PhraseClass.of(4))
        assertEquals(PhraseClass.COMPACT, PhraseClass.of(5))
        assertEquals(PhraseClass.MEDIUM, PhraseClass.of(6))
        assertEquals(PhraseClass.MEDIUM, PhraseClass.of(8))
        assertEquals(PhraseClass.LONG, PhraseClass.of(9))
        assertEquals(KwsParams(3.0, 0.05), ok("Nova").defaultParams) // shortest phrase has 5 tokens
        assertEquals(KwsParams(2.5, 0.08), ok("Astrid").defaultParams) // 6 tokens
        assertEquals(KwsParams(2.5, 0.08), ok("Alexandria").defaultParams) // bare phrase, 7 tokens
        assertTrue(ok("Luna").keywords().lines().first().contains(":2.5 #0.08")) // 6 tokens: HE Y ▁ LU N A
    }

    @Test fun tooShortOrTooLongNamesAreRefused() {
        assertEquals(WakeWordReject.TOO_SHORT, reason("Al"))
        assertEquals(WakeWordReject.TOO_SHORT, reason("Bo"))
        assertEquals(WakeWordReject.TOO_LONG, reason("Abcdefghijklmnopqrstuvwxyz"))
        // the model has no way to piece the name together
        val none = io.github.enricof64.eri.shared.assist.voice.wake.KwsTokenizer { null }
        val r = WakeWordGenerator.generate("Nova", none) as WakeWordGeneration.Rejected
        assertEquals(WakeWordReject.NOT_TOKENISABLE, r.reason)
    }

    @Test fun aNameWhoseGreetingPhraseIsTooShortIsRefused() {
        // «Hey» + one-piece name = 3 tokens: too little to tell from speech
        val tiny = io.github.enricof64.eri.shared.assist.voice.wake.KwsTokenizer { t ->
            when (t) { "HEY JOE" -> listOf("▁HE", "Y", "▁JOE"); "JOE" -> listOf("▁JOE"); else -> listOf("▁X") }
        }
        val r = WakeWordGenerator.generate("Joe", tiny)
        assertEquals(WakeWordReject.TOO_SHORT, (r as WakeWordGeneration.Rejected).reason)
    }

    @Test fun theSpecCarriesTheLabelAndKeywords() {
        val s = ok("Nova").spec(KwsParams(2.0, 0.1))
        assertEquals(GeneratedWakeWord.CUSTOM_ID, s.id)
        assertEquals("Hey Nova", s.label)
        assertTrue(s.keywords.contains(":2.0 #0.1 @CUSTOM_HEY"))
    }

    @Test fun theDisplayedLabelKeepsTheNameAsWritten() {
        assertEquals("Hey Marie-Claire", ok("Marie-Claire").label)
    }
}
