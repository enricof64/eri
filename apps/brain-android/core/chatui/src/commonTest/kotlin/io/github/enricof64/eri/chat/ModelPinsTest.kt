// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ModelPins
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** SPEC §73.3: the pinned cloud models: the pure rules, and the wire name on the chat preferences. */
class ModelPinsTest {
    private fun local(id: String) = CodeModelInfo(id = id, label = id)
    private fun api(id: String) = CodeModelInfo(id = id, label = id, paid = true, cloud = true)
    private val models = listOf(local("l"), api("a"), api("b"), api("c"), api("d"), api("e"))

    @Test fun neverCustomisedPinsNothingSoNoProviderIsFavoured() {
        assertEquals(emptyList(), ModelPins.effective(models, null))
        assertEquals(emptyList(), ModelPins.effective(models, emptyList()))
    }

    @Test fun aSavedListWinsInItsOrderAndDropsWhatTheServerNoLongerLists() {
        assertEquals(listOf("d", "a"), ModelPins.effective(models, listOf("d", "gone", "a", "d", "l")))
    }

    @Test fun toggleAddsAtTheEndAndRemoves() {
        assertEquals(listOf("b"), ModelPins.toggle(models, null, "b"))
        assertEquals(listOf("a", "e"), ModelPins.toggle(models, listOf("a"), "e"))
        assertEquals(listOf("a"), ModelPins.toggle(models, listOf("a", "e"), "e"))
    }

    @Test fun moveSwapsWithTheNeighbourAndStopsAtTheEnds() {
        val pins = listOf("a", "b", "c")
        assertEquals(listOf("a", "c", "b"), ModelPins.move(models, pins, "c", -1))
        assertEquals(pins, ModelPins.move(models, pins, "a", -1))
        assertEquals(pins, ModelPins.move(models, pins, "c", 1))
        assertEquals(pins, ModelPins.move(models, pins, "e", 1))
    }

    @Test fun thePinsTravelAsPinnedModelsAndNullMeansUnchanged() {
        val body = BrainJson.encodeToString(ChatPrefs.serializer(), ChatPrefs(showThinking = true, pinnedModels = listOf("a", "b")))
        assertEquals(true, body.contains("\"pinned_models\":[\"a\",\"b\"]"))
        assertEquals(false, BrainJson.encodeToString(ChatPrefs.serializer(), ChatPrefs()).contains("pinned_models"))
        assertNull(BrainJson.decodeFromString(ChatPrefs.serializer(), """{"show_thinking":true}""").pinnedModels)
        assertEquals(emptyList(), BrainJson.decodeFromString(ChatPrefs.serializer(), """{"pinned_models":[]}""").pinnedModels)
    }
}
