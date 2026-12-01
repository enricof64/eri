// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatModels
import io.github.enricof64.eri.chat.ui.PICKER_MAIN_API
import io.github.enricof64.eri.chat.ui.PickerGroups
import io.github.enricof64.eri.chat.ui.isCustomEffort
import io.github.enricof64.eri.chat.ui.pillThinkingState
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.ModelThinking
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §722: the model picker's groups, the «not recommended» mark and the model descriptions. */
class ModelPickerTest {
    private fun local(id: String) = CodeModelInfo(id = id, label = id)
    private fun api(id: String, available: Boolean = true) = CodeModelInfo(id = id, label = id, paid = true, cloud = true, available = available)

    @Test fun localModelsAreOneGroupAndApiModelsAreCappedWithTheSelectedOneKeptUp() {
        val models = listOf(local("l1"), api("a"), api("b"), api("c"), api("d"), api("e"))
        val g = PickerGroups.of(models, selected = "e", defaultId = null)
        assertEquals(listOf("l1"), g.local.map { it.id })
        assertEquals(listOf("a", "b", "c", "e"), g.main.map { it.id })
        assertEquals(listOf("d"), g.more.map { it.id })
        assertEquals(PICKER_MAIN_API + 1, g.main.size)
    }

    @Test fun theDefaultModelIsNotListedTwice() {
        val g = PickerGroups.of(listOf(local("def"), local("other")), selected = null, defaultId = "def")
        assertEquals(listOf("other"), g.local.map { it.id })
    }

    @Test fun fewApiModelsLeaveNoMoreGroup() {
        val g = PickerGroups.of(listOf(api("a"), api("b")), null, null)
        assertTrue(g.more.isEmpty())
    }

    @Test fun theEffortMarkShowsOnlyWhenTheLevelIsNotTheRecommendedOne() {
        val opts = listOf("off", "low", "medium", "high")
        assertFalse(isCustomEffort("medium", "medium", opts))
        assertTrue(isCustomEffort("medium", "high", opts))
        assertTrue(isCustomEffort("medium", "off", opts))
        assertFalse(isCustomEffort(null, "high", opts))
        assertFalse(isCustomEffort("medium", "high", emptyList()))
        assertFalse(isCustomEffort("medium", null, opts))
    }

    @Test fun theModelChipAlwaysCarriesTheThinkingStateOfAModelThatCanThink() {
        val opts = listOf("off", "low", "medium", "high")
        assertEquals("off", pillThinkingState(opts, "off"))
        assertEquals("medium", pillThinkingState(opts, "medium"))
        assertEquals("on", pillThinkingState(listOf("off", "on"), "on"))
        assertNull(pillThinkingState(emptyList(), "off"))
        assertNull(pillThinkingState(opts, null))
    }

    @Test fun recommendedIsTheDefaultLevelElseTheStartOptionAndOnlyAnOfferedOne() {
        val withDefault = ModelThinking(supportsThinking = true, reasoningLevels = listOf("low", "medium", "high"), defaultReasoningLevel = "medium")
        assertEquals("medium", ChatModels.recommended(withDefault))
        val none = ModelThinking(supportsThinking = false)
        assertNull(ChatModels.recommended(none))
    }

    @Test fun descriptionsFollowTheLanguageThenEnglishThenNothing() {
        val m = local("x").copy(description = mapOf("it" to "uno", "en" to "one"))
        assertEquals("uno", m.descriptionIn("it"))
        assertEquals("one", m.descriptionIn("fr"))
        assertEquals("", local("y").descriptionIn("it"))
    }
}
