// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatModels
import io.github.enricof64.eri.chat.conversation.ModelChoiceState
import io.github.enricof64.eri.chat.conversation.ThinkingUi
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

// SPEC §842: the Style slider is described by the server; the app holds no stop names and no temperature.
// Fictional data only.
private const val ROW = """{"id":"m1","label":"M1","style_adjustable":true,"style_adjustable_thinking":false,
  "style_options":[{"id":-2,"label":{"en":"Precise","it":"Preciso"}},{"id":-1,"label":{"en":"Sober"}},
  {"id":0,"label":{"en":"Neutral"},"default":true},{"id":1,"label":{"en":"Creative"}},{"id":2,"label":{"en":"Very creative"}}]}"""

class StyleRulesTest {
    private val model = BrainJson.decodeFromString(CodeModelInfo.serializer(), ROW)
    private val state = ModelChoiceState(models = listOf(model), selected = "m1")

    @Test fun theRowCarriesTheServersStops() {
        assertEquals(listOf(-2, -1, 0, 1, 2), model.styleOptions.map { it.id })
        assertEquals("Preciso", model.styleOptions.first().labelIn("it"))
        assertEquals("Sober", model.styleOptions[1].labelIn("it"), "no Italian wording: English")
    }

    @Test fun anOlderServerHasNoSlider() {
        val old = BrainJson.decodeFromString(CodeModelInfo.serializer(), """{"id":"o","label":"O"}""")
        val ui = ChatModels.withStyle(ThinkingUi(), ModelChoiceState(models = listOf(old), selected = "o"), 1)
        assertTrue(ui.styleOptions.isEmpty())
        assertNull(ui.style)
    }

    @Test fun theSliderShowsForTheReasoningStateTheServerAllows() {
        val plain = ChatModels.withStyle(ThinkingUi(), state, null)
        assertEquals(5, plain.styleOptions.size)
        assertEquals(0, plain.style, "none chosen: the model's own (default) stop")
        // reasoning on: this model is not adjustable then (the provider fixes the temperature)
        val thinking = ThinkingUi(options = listOf("off", "high"), option = "high")
        assertTrue(ChatModels.withStyle(thinking, state, 1).styleOptions.isEmpty())
    }

    @Test fun aChosenStopIsKeptAndAnUnknownOneIsTheDefault() {
        assertEquals(-2, ChatModels.withStyle(ThinkingUi(), state, -2).style)
        assertEquals(0, ChatModels.withStyle(ThinkingUi(), state, 9).style)
    }
}
