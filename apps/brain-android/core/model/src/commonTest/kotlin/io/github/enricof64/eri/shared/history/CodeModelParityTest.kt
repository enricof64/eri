// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

// SPEC §125. Fictional data only.
class CodeModelParityTest {
    @Test fun codeModelsCarryTheVariantAndStartFields() {
        val list = BrainJson.decodeFromString(CodeModelList.serializer(), """{"results":[
            {"id":"local-27b","label":"Local 27B","code_roles":["executor","planner"],"supports_thinking":true,
             "reasoning_levels":["low","medium","high"],"reasoning_options":["off","low","medium","high"],
             "default_reasoning":"off","start_reasoning":"high"},
            {"id":"local-27b-high","label":"Local 27B","code_roles":["executor"],"variant_of":"local-27b","variant_reasoning":"high"}],
            "defaults":{"code_executor":"local-27b-high"}}""")
        val base = list.results[0]
        assertEquals("high", base.startReasoning)
        assertEquals(listOf("off", "low", "medium", "high"), base.thinking.options)
        assertNull(base.variantOf)
        val v = list.results[1]
        assertEquals("local-27b", v.variantOf)
        assertEquals("high", v.variantReasoning)
    }

    @Test fun sessionsCarryTheNamedModels() {
        val s = BrainJson.decodeFromString(CodeSession.serializer(), """{"id":"s1","model":"local-27b-high",
            "model_info":{"id":"local-27b-high","model":"local-27b","label":"Local 27B","reasoning":"high","paid":false,"cloud":false},
            "planner_model_info":null}""")
        assertEquals("Local 27B", s.modelInfo!!.label)
        assertEquals("local-27b", s.modelInfo.model)
        assertEquals("high", s.modelInfo.reasoning)
        assertNull(s.plannerModelInfo)
        // an older server: no model_info at all
        assertNull(BrainJson.decodeFromString(CodeSession.serializer(), """{"id":"s2","model":"x"}""").modelInfo)
    }

    @Test fun requestsOmitAnUnchosenReasoning() {
        val body = BrainJson.encodeToString(CodeModelChangeRequest.serializer(), CodeModelChangeRequest(reasoning = "low"))
        assertEquals("""{"reasoning":"low"}""", body)
    }
}
