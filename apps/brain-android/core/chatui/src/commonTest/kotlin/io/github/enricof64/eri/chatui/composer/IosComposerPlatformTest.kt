// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** SPEC 611: what the shared composer reads of the iOS dictation. */
class IosComposerPlatformTest {
    @Test fun everyPhaseHasItsSharedTwin() {
        assertEquals(DictationPhase.IDLE, DictationUi().toShared().phase)
        assertEquals(DictationPhase.RECORDING, DictationUi(DictationUi.Phase.RECORDING).toShared().phase)
        assertEquals(DictationPhase.TRANSCRIBING, DictationUi(DictationUi.Phase.TRANSCRIBING).toShared().phase)
        assertNull(DictationUi().toShared().error)
    }

    @Test fun everyErrorHasItsSharedTwin() {
        assertEquals(DictationError.MIC, DictationUi(error = DictationUi.Error.MIC_DENIED).toShared().error)
        assertEquals(DictationError.NO_SPEECH, DictationUi(error = DictationUi.Error.NO_SPEECH).toShared().error)
        assertEquals(DictationError.OFFLINE, DictationUi(error = DictationUi.Error.OFFLINE).toShared().error)
        assertEquals(DictationError.FAILED, DictationUi(error = DictationUi.Error.FAILED).toShared().error)
    }
}
