// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ReasoningToggle
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ReasoningToggleTest {
    private val deep = "model-deep"

    @Test fun aNewChatStartsOff() {
        assertFalse(ReasoningToggle.initial(null, null, deep))
    }

    @Test fun theStoredChoiceWins() {
        assertTrue(ReasoningToggle.initial(conv("c1"), true, deep))
        assertFalse(ReasoningToggle.initial(conv("c1").copy(model = deep), false, deep))
    }

    @Test fun legacyReasonVariantMapsToTheAssistantWithTheToggleOn() {
        assertTrue(ReasoningToggle.initial(conv("c1").copy(model = deep), null, deep))
        assertFalse(ReasoningToggle.initial(conv("c1").copy(model = deep, agentId = "a1"), null, deep))
        assertFalse(ReasoningToggle.initial(conv("c1").copy(model = "model-fast"), null, deep))
    }

    @Test fun noReasoningModelNoToggle() {
        assertFalse(ReasoningToggle.initial(conv("c1").copy(model = deep), true, null))
    }

    @Test fun supportedParameterEnablesToggle() {
        assertTrue(ReasoningToggle.initial(conv("c1"), true, null, supported = true))
    }
}
