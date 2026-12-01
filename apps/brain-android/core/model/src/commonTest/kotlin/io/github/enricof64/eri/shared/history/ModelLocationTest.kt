// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// Fictional data only.
class ModelLocationTest {
    @Test fun aPlainRegistryModelRunsOnTheServer() {
        assertEquals(ModelLocation.SERVER, CodeModelInfo(id = "local-chat").location())
    }

    @Test fun aCloudOrPaidModelIsAnApi() {
        assertEquals(ModelLocation.API, CodeModelInfo(id = "x", cloud = true).location())
        assertEquals(ModelLocation.API, CodeModelInfo(id = "y", paid = true).location())
        assertEquals(ModelLocation.API, CodeModelInfo(id = "z", cloud = true, paid = true).location())
    }

    // One name per model in every picker, the web's `pickerText`: «Qwen 3.8 27B - locale», «Claude Opus 5.5 - API».
    @Test fun theServersNameAlreadySaysWhereTheModelRuns() {
        assertEquals("Qwen 3.8 27B - locale", pickerText("Qwen 3.8 27B - locale", "locale"))
        assertEquals("Claude Opus 5.5 - API", pickerText("Claude Opus 5.5 - API", "API"))
        assertEquals("Claude Opus 5.5 \u00b7 API", pickerText("Claude Opus 5.5 \u00b7 API", "API"))
        assertEquals("Gemma 4 E2B - Telefono", pickerText("Gemma 4 E2B - Telefono", "telefono"))   // any case
        assertTrue(modelNameHasLocation("Qwen 3.8 27B - locale"))
        assertFalse(modelNameHasLocation("ERI"))
    }

    @Test fun anOlderServersNameIsCompletedWithTheTag() {
        assertEquals("ERI - locale", pickerText("ERI", "locale"))
        assertEquals("ERI", pickerText("ERI", ""))
    }
}
