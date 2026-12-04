// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.PaidAmount
import io.github.enricof64.eri.shared.history.ReasoningLabels
import io.github.enricof64.eri.shared.history.ReasoningOptionDetail
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ComposerRulesTest {
    private val local = ModelThinking(supportsThinking = true, reasoningLevels = listOf("low", "medium", "high"),
        reasoningOptions = listOf("off", "low", "medium", "high"), defaultReasoning = "off")
    private val api = ModelThinking(supportsThinking = true, reasoningLevels = listOf("low", "high", "max"),
        reasoningOptions = listOf("off", "low", "high", "max"))
    private val lowOnly = ModelThinking(supportsThinking = true, reasoningLevels = listOf("low", "medium"),
        reasoningOptions = listOf("low", "medium"), thinkingToggle = false)

    @Test fun noChoiceStartsFromTheServersOption() {
        assertEquals("off", ComposerRules.option(local, null))
        assertEquals("medium", ComposerRules.option(local.copy(defaultReasoning = "medium"), null))
    }

    @Test fun aChoiceTheModelOffersIsKept() {
        assertEquals("high", ComposerRules.option(local, "high"))
        assertEquals("off", ComposerRules.option(local, "off"))
    }

    @Test fun aMissingLevelBecomesTheModelsDefaultNeverOff() {
        val lowDefault = lowOnly.copy(defaultReasoningLevel = "medium")
        assertEquals("medium", ComposerRules.option(lowDefault, "high"))
        assertEquals("medium", ComposerRules.option(lowDefault, "xhigh"))
        val apiDefault = api.copy(defaultReasoningLevel = "high")
        assertEquals("high", ComposerRules.option(apiDefault, "medium"))
        assertEquals("high", ComposerRules.option(apiDefault, "xhigh"))
    }

    @Test fun optionsAndDefaultComeFromTheServersDescriptorsWhateverTheIds() {
        // made-up ids: nothing in the app knows them
        val fake = ModelThinking(supportsThinking = true, defaultReasoningLevel = "b",
            optionsDetail = listOf(
                ReasoningOptionDetail("off", mapOf("en" to "Nope"), off = true),
                ReasoningOptionDetail("a", mapOf("en" to "Alpha")),
                ReasoningOptionDetail("b", mapOf("en" to "Beta"), isDefault = true),
                ReasoningOptionDetail("c", mapOf("it" to "Gamma"))))
        assertEquals(listOf("off", "a", "b", "c"), fake.options)
        assertEquals("c", ComposerRules.option(fake, "c"))
        assertEquals("b", ComposerRules.option(fake, "medium"))                       // an id it lacks: its default
        assertEquals(true to "c", ComposerRules.turnThinking(fake, "c"))              // sent verbatim
        assertEquals("Alpha", fake.optionsDetail[1].labelIn("it"))                    // no it: English
        assertEquals("Gamma", fake.optionsDetail[3].labelIn("en"))                    // no en: the first sent
        assertTrue(ComposerRules.showCostHint("c", apiModel = true, caps = fake))
        assertFalse(ComposerRules.showCostHint("a", apiModel = true, caps = fake))
        ReasoningLabels.record(fake.optionsDetail)
        assertEquals("Alpha", ReasoningLabels.of("a", "en"))
        assertNull(ReasoningLabels.of("zzz", "en"))
    }

    @Test fun twoModelsSharingAnIdKeepTheirOwnWording() {
        val a = listOf(ReasoningOptionDetail("high", mapOf("en" to "High"), hint = mapOf("en" to "Slower")))
        val b = listOf(ReasoningOptionDetail("high", mapOf("en" to "Balanced")))
        ReasoningLabels.record("model-a", a)
        ReasoningLabels.record("model-b", b)
        assertEquals("High", ReasoningLabels.of("high", "en", "model-a"))
        assertEquals("Balanced", ReasoningLabels.of("high", "en", "model-b"))
        assertEquals("High", ReasoningLabels.resolve("high", "en", a))               // the model's own list wins over the fallback
        assertEquals("Balanced", ReasoningLabels.resolve("high", "en", b))
        assertEquals("Slower", ReasoningLabels.hint("high", "en", a))
        assertNull(ReasoningLabels.hint("high", "en", b))
    }

    @Test fun offOnAnAlwaysThinkingModelIsNotOffAnymore() {
        assertEquals("low", ComposerRules.option(lowOnly, "off"))
    }

    @Test fun onBecomesTheDefaultLevel() {
        assertEquals("medium", ComposerRules.option(lowOnly.copy(defaultReasoningLevel = "medium"), "on"))
    }

    @Test fun turnFieldsFollowTheOption() {
        assertEquals(false to null, ComposerRules.turnThinking(local, "off"))
        assertEquals(true to null, ComposerRules.turnThinking(local, "on"))
        assertEquals(true to "high", ComposerRules.turnThinking(local, "high"))
        assertEquals(null to null, ComposerRules.turnThinking(null, "high"))
    }

    @Test fun capsAreThoseOfWhoAnswers() {
        val a = CodeModelInfo(id = "a", supportsThinking = true, reasoningOptions = listOf("off", "low"), reasoningLevels = listOf("low"))
        val b = CodeModelInfo(id = "b")
        val def = CodeModelInfo(id = "d", supportsThinking = true, reasoningOptions = listOf("off", "high"), reasoningLevels = listOf("high"))
        assertEquals(listOf("off", "low"), ComposerRules.caps(listOf(a, b), "a", def, null)?.options)
        assertNull(ComposerRules.caps(listOf(a, b), "b", def, null))
        assertEquals(listOf("off", "high"), ComposerRules.caps(listOf(a, b), null, def, null)?.options)
        assertNull(ComposerRules.caps(listOf(a, b), null, null, null))
    }

    @Test fun onlyAvailableModelsAreOffered() {
        val ms = listOf(CodeModelInfo(id = "a"), CodeModelInfo(id = "b", available = false), CodeModelInfo(id = "c", variantOf = "a"))
        assertEquals(listOf("a"), ComposerRules.usable(ms).map { it.id })
        assertNull(ComposerRules.validSelection(ComposerRules.usable(ms), "b"))
    }

    @Test fun theCostHintIsForHigherLevelsOnApiModelsOnly() {
        assertTrue(ComposerRules.showCostHint("high", apiModel = true))
        assertFalse(ComposerRules.showCostHint("low", apiModel = true))
        assertFalse(ComposerRules.showCostHint("high", apiModel = false))
    }

    @Test fun aPaidModelAsksOncePerConversation() {
        val paid = CodeModelInfo(id = "p", paid = true)
        assertTrue(ComposerRules.needsConfirmation(paid, emptySet(), "c1"))
        assertFalse(ComposerRules.needsConfirmation(paid, setOf("c1"), "c1"))
        assertFalse(ComposerRules.needsConfirmation(CodeModelInfo(id = "l"), emptySet(), "c1"))
    }

    @Test fun moneyHasAsManyDecimalsAsItNeeds() {
        assertEquals("0.012 $", ComposerRules.money(PaidAmount(0.0124, "USD"), decimalComma = false))
        assertEquals("0.0042 $", ComposerRules.money(PaidAmount(0.0042, "USD"), decimalComma = false))
        assertEquals("0,125 €", ComposerRules.money(PaidAmount(0.125, "EUR"), decimalComma = true))
        assertEquals("1.25 $", ComposerRules.money(PaidAmount(1.25, "USD"), decimalComma = false))
    }

    @Test fun condenseErrorCodes() {
        assertEquals(CondenseFailure.NOTHING, ComposerRules.condenseFailure("context.nothing_to_condense"))
        assertEquals(CondenseFailure.BUSY, ComposerRules.condenseFailure("context.busy"))
        assertEquals(CondenseFailure.READ_ONLY, ComposerRules.condenseFailure("history.read_only"))
        assertEquals(CondenseFailure.FAILED, ComposerRules.condenseFailure("anything"))
    }

    @Test fun theTagStaysOutOfTheName() {
        assertEquals("Main 27B", plainModelName(CodeModelInfo(id = "x", label = "Main 27B - local")))
        assertEquals("Large", plainModelName(CodeModelInfo(id = "x", label = "Large - API")))
        assertEquals("Plain", plainModelName(CodeModelInfo(id = "x", label = "Plain")))
    }
}
