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
        assertEquals("▁HE Y ▁NO V A :2.5 #0.10 @NOVA\n▁E H I ▁NO V A :2.5 #0.10 @NOVA", w.keywords())
    }

    @Test fun theGeneratorReproducesTheMeasuredEriLineExactly() {
        // «ERI» = 2 name pieces: the short class, the pair measured in SPEC §178
        assertEquals("▁HE Y ▁E RI :3.0 #0.05 @ERI", ok("ERI").keywords().lines().first())
    }

    /**
     * PARITY WITH THE SERVER: these strings are the output of `brain-assist/assist/voice/wake_word.py`
     * (`generate(name)["keywords"]`, generator 1) for the same names; the server is the single source of truth.
     * If the server's rules change, regenerate them and update `PhraseClass`.
     */
    @Test fun matchesTheServerGeneratorForFixedNames() {
        val golden = mapOf(
            "Nova" to "▁HE Y ▁NO V A :2.5 #0.10 @NOVA\n▁E H I ▁NO V A :2.5 #0.10 @NOVA",
            "Luna" to "▁HE Y ▁ LU N A :2.5 #0.10 @LUNA\n▁E H I ▁ LU N A :2.5 #0.10 @LUNA",
            "Eva" to "▁HE Y ▁E V A :2.5 #0.10 @EVA\n▁E H I ▁E V A :2.5 #0.10 @EVA",
            "Astrid" to "▁HE Y ▁AS T RI D :2.5 #0.10 @ASTRID\n▁E H I ▁AS T RI D :2.5 #0.10 @ASTRID",
            "Alexandria" to "▁HE Y ▁A LE X AN D RI A :2.0 #0.15 @ALEXANDRIA\n▁E H I ▁A LE X AN D RI A :2.0 #0.15 @ALEXANDRIA\n▁A LE X AN D RI A :2.0 #0.15 @ALEXANDRIA",
            "Marie-Claire" to "▁HE Y ▁MA RI E ▁C LA I RE :2.0 #0.15 @MARIE_CLAIRE\n▁E H I ▁MA RI E ▁C LA I RE :2.0 #0.15 @MARIE_CLAIRE\n▁MA RI E ▁C LA I RE :2.0 #0.15 @MARIE_CLAIRE",
            "Zephyr" to "▁HE Y ▁ Z E PH Y R :2.0 #0.15 @ZEPHYR\n▁E H I ▁ Z E PH Y R :2.0 #0.15 @ZEPHYR\n▁ Z E PH Y R :2.0 #0.15 @ZEPHYR",
            "Max" to "▁HE Y ▁MA X :3.0 #0.05 @MAX\n▁E H I ▁MA X :3.0 #0.05 @MAX",
        )
        for ((n, kw) in golden) assertEquals(kw, ok(n).keywords(), n)
    }

    @Test fun everyLineIsAWellFormedSherpaKeyword() {
        val re = Regex("""^▁\S*( \S+)* :\d+(\.\d+)? #0\.\d\d @[A-Z0-9_]+$""")
        for (n in listOf("Nova", "Luna", "Eva", "Astrid", "Alexandria", "Marie-Claire", "Zephyr")) {
            ok(n).keywords().lines().forEach { assertTrue(re.matches(it), "malformed for $n: «$it»") }
        }
    }

    @Test fun onlyTheLongClassListensForTheBareName() {
        assertTrue(ok("Astrid").phrases.none { it.variant == WakeVariant.BARE })
        assertTrue(ok("Alexandria").phrases.any { it.variant == WakeVariant.BARE })
        assertTrue(ok("Nova").phrases.none { it.variant == WakeVariant.BARE })
    }

    @Test fun classAndParamsFollowTheNamePieces() {
        assertEquals(PhraseClass.SHORT, PhraseClass.of(1))
        assertEquals(PhraseClass.SHORT, PhraseClass.of(2))
        assertEquals(PhraseClass.MEDIUM, PhraseClass.of(3))
        assertEquals(PhraseClass.MEDIUM, PhraseClass.of(4))
        assertEquals(PhraseClass.LONG, PhraseClass.of(5))
        assertEquals(KwsParams(3.0, 0.05), PhraseClass.SHORT.params)
        assertEquals(KwsParams(2.5, 0.10), PhraseClass.MEDIUM.params)
        assertEquals(KwsParams(2.0, 0.15), PhraseClass.LONG.params)
        assertEquals(KwsParams(2.5, 0.10), ok("Nova").defaultParams)
        assertEquals(KwsParams(3.0, 0.05), ok("ERI").defaultParams)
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

    @Test fun theSpecCarriesTheLabelAndKeywords() {
        val s = ok("Nova").spec(KwsParams(2.0, 0.1))
        assertEquals(GeneratedWakeWord.CUSTOM_ID, s.id)
        assertEquals("Hey Nova", s.label)
        assertTrue(s.keywords.contains(":2.0 #0.10 @NOVA"))
    }

    @Test fun theDisplayedLabelKeepsTheNameAsWritten() {
        assertEquals("Hey Marie-Claire", ok("Marie-Claire").label)
    }
}
