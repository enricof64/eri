// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.RelinkUi
import io.github.enricof64.eri.messaggi.ui.relinkUiFor
import io.github.enricof64.eri.shared.model.BridgeRelinkStep
import kotlinx.serialization.json.Json
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class RelinkStepTest {
    @Test fun theServersCookiesStepOpensTheGoogleSignIn() {
        val json = Json { ignoreUnknownKeys = true }
        val step = json.decodeFromString(
            BridgeRelinkStep.serializer(),
            """{"flow":"f1","step":"cookies","login_url":"https://accounts.google.com/AccountChooser","fields":["SID","OSID"]}""",
        )
        assertEquals(RelinkUi.SignIn("https://accounts.google.com/AccountChooser"), relinkUiFor(step))
    }

    @Test fun doneAndUnknownSteps() {
        assertEquals(RelinkUi.Done, relinkUiFor(BridgeRelinkStep(step = "done")))
        assertNull(relinkUiFor(BridgeRelinkStep(step = "emoji", emoji = "x")))
    }
}
