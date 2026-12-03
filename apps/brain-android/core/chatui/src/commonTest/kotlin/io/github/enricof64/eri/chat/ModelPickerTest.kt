// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatModels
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

    @Test fun withNothingPinnedOnlyTheSelectedApiModelStaysUpAndNoProviderIsFavoured() {
        val models = listOf(local("l1"), api("a"), api("b"), api("c"), api("d"), api("e"))
        val g = PickerGroups.of(models, selected = "e", defaultId = null, pins = emptyList())
        assertEquals(listOf("l1"), g.local.map { it.id })
        assertEquals(listOf("e"), g.main.map { it.id })
        assertEquals(listOf("a", "b", "c", "d"), g.more.map { it.id })
        assertTrue(PickerGroups.of(models, null, null, pins = emptyList()).main.isEmpty())
        // a list with no pinning at all (ERI Code's) keeps the first three up
        assertEquals(listOf("a", "b", "c", "e"), PickerGroups.of(models, "e", null).main.map { it.id })
    }

    @Test fun pinnedApiModelsGoFirstInThePersonsOrderTheSelectedOneStaysUpAndTheRestIsMore() {
        val models = listOf(local("l1"), api("a"), api("b"), api("c"), api("d"), api("e"))
        val g = PickerGroups.of(models, selected = "a", defaultId = null, pins = listOf("d", "c"))
        assertEquals(listOf("d", "c", "a"), g.main.map { it.id })
        assertEquals(listOf("b", "e"), g.more.map { it.id })
        // none pinned on purpose: everything is under «more»; a pin the server no longer lists is ignored
        val none = PickerGroups.of(models, null, null, pins = emptyList())
        assertTrue(none.main.isEmpty()); assertEquals(listOf("a", "b", "c", "d", "e"), none.more.map { it.id })
        assertEquals(listOf("c"), PickerGroups.of(models, null, null, pins = listOf("gone", "c")).main.map { it.id })
    }

    @Test fun theDefaultModelIsNotListedTwice() {
        val g = PickerGroups.of(listOf(local("def"), local("other")), selected = null, defaultId = "def")
        assertEquals(listOf("other"), g.local.map { it.id })
    }

    @Test fun fewApiModelsLeaveNoMoreGroup() {
        val g = PickerGroups.of(listOf(api("a"), api("b")), null, null, pins = listOf("b", "a"))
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

    @Test fun recommendedIsTheModelsOwnDefaultFirst() {
        val own = ModelThinking(supportsThinking = true, reasoningLevels = listOf("low", "medium", "high"), defaultReasoningLevel = "medium",
            reasoningOptions = listOf("off", "low", "medium", "high"), defaultReasoningOption = "off")
        assertEquals("off", ChatModels.recommended(own))
        assertEquals("medium", ChatModels.recommended(own.copy(defaultReasoningOption = null)))
        assertEquals("medium", ChatModels.recommended(own.copy(defaultReasoningOption = "xhigh")))   // not offered: ignored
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
