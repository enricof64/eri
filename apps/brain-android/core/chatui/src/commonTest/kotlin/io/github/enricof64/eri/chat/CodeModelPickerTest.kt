// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeEffort
import io.github.enricof64.eri.chat.code.CodeModelChoice
import io.github.enricof64.eri.chat.ui.PickerGroups
import io.github.enricof64.eri.chat.ui.isCustomEffort
import io.github.enricof64.eri.shared.history.CodeModelInfo
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// SPEC §736: ERI Code uses ERI Chat's model picker. The rules below are the shared ones, fed with ERI Code's rows. Fictional data only.
class CodeModelPickerTest {
    private val levels = listOf("off", "low", "medium", "high")
    private val local = CodeModelInfo("local-27b", label = "Local 27B", codeRoles = listOf("executor", "planner"),
        supportsThinking = true, reasoningLevels = listOf("low", "medium", "high"), reasoningOptions = levels,
        defaultReasoning = "medium", defaultReasoningLevel = "medium", startReasoning = "high")
    private val variant = CodeModelInfo("local-27b-high", label = "Local 27B", codeRoles = listOf("executor"),
        variantOf = "local-27b", variantReasoning = "high")
    private val plain = CodeModelInfo("plain-coder", label = "Plain Coder", codeRoles = listOf("executor"))
    private fun api(id: String, available: Boolean = true) = CodeModelInfo("v/$id", label = id, paid = true, cloud = true, available = available,
        codeRoles = listOf("executor", "planner"), supportsThinking = true, reasoningOptions = listOf("off", "on"), startReasoning = "off")
    private val rows = listOf(variant, local, plain, api("a"), api("b"), api("c"), api("d"), api("e", available = false))

    @Test fun theExecutorPickerListsBaseModelsOnlyLocalBeforeApiWithTheChatGroups() {
        val executors = CodeModelChoice.forRole(rows, "executor")
        assertFalse(executors.any { it.variantOf != null })
        val g = PickerGroups.of(executors, selected = "local-27b", defaultId = null)
        assertEquals(listOf("local-27b", "plain-coder"), g.local.map { it.id })
        assertEquals(listOf("v/a", "v/b", "v/c"), g.main.map { it.id })
        // the unavailable model is listed (dimmed, with its reason) under «More models», never dropped
        assertEquals(listOf("v/d", "v/e"), g.more.map { it.id })
    }

    @Test fun anApiModelPickedByTheSessionStaysInTheMainGroup() {
        val g = PickerGroups.of(CodeModelChoice.forRole(rows, "executor"), selected = "v/d", defaultId = null)
        assertEquals(listOf("v/a", "v/b", "v/c", "v/d"), g.main.map { it.id })
    }

    @Test fun thePlannerPickerListsThePlannerRolesOnly() {
        val g = PickerGroups.of(CodeModelChoice.forRole(rows, "planner"), selected = null, defaultId = null)
        assertEquals(listOf("local-27b"), g.local.map { it.id })
    }

    @Test fun effortIsTheModelsOptionsWithTheOptionInForceAndTheChatsRecommendedLevel() {
        val e = CodeModelChoice.effort(rows, "local-27b", "low")
        assertEquals(levels, e.options)
        assertEquals("low", e.option)
        assertEquals("medium", e.recommended)
        assertTrue(e.marked)
    }

    @Test fun noChoiceStartsFromTheServersStartOptionAndTheMarkFollowsTheChatRule() {
        val e = CodeModelChoice.effort(rows, "local-27b", null)
        assertEquals("high", e.option)
        assertEquals(isCustomEffort(e.recommended, e.option, e.options), e.marked)
        assertFalse(CodeModelChoice.effort(rows, "local-27b", "medium").marked)
    }

    @Test fun aChoiceTheModelDoesNotOfferFallsBackToItsStart() {
        assertEquals("high", CodeModelChoice.effort(rows, "local-27b", "xhigh").option)
    }

    @Test fun aModelWithoutReasoningHasNoEffortRow() {
        assertEquals(CodeEffort.NONE, CodeModelChoice.effort(rows, "plain-coder", "high"))
        assertTrue(CodeModelChoice.effort(rows, "plain-coder", null).options.isEmpty())
        assertEquals(CodeEffort.NONE, CodeModelChoice.effort(rows, "not-listed", "high"))
        assertNull(CodeModelChoice.effort(rows, null, null).option)
    }

    @Test fun anOnOffModelOffersTwoOptionsAndIsUnmarkedWhileItRunsAsItsDefault() {
        val e = CodeModelChoice.effort(rows, "v/a", null)
        assertEquals(listOf("off", "on"), e.options)
        assertEquals("off", e.option)
        assertEquals("off", e.recommended)
        assertFalse(e.marked)
        assertTrue(CodeModelChoice.effort(rows, "v/a", "on").marked)
    }

    @Test fun aPersonalDefaultThatDiffersFromTheModelsOwnShowsTheMarkAsInChat() {
        // `start_reasoning` is the person's default; ERI Chat marks the same case (its option comes from the same preference)
        val personal = local.copy(startReasoning = "high")
        val e = CodeModelChoice.effort(listOf(personal), "local-27b", null)
        assertEquals("high", e.option)
        assertEquals("medium", e.recommended)
        assertTrue(e.marked)
        assertFalse(CodeModelChoice.effort(listOf(local.copy(startReasoning = "medium")), "local-27b", null).marked)
    }
}
