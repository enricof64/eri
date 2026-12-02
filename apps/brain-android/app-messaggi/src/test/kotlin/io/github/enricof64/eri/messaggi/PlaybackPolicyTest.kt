// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import android.media.AudioManager
import io.github.enricof64.eri.messaggi.data.EarpieceRoute
import io.github.enricof64.eri.messaggi.data.FocusAction
import io.github.enricof64.eri.messaggi.data.focusAction
import io.github.enricof64.eri.messaggi.data.mayHoldProximityScreenOff
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class PlaybackPolicyTest {
    @Test fun permanentLossPausesAndDoesNotResume() {
        assertEquals(FocusAction.PAUSE_FOR_GOOD, focusAction(AudioManager.AUDIOFOCUS_LOSS, playing = true, pausedByFocus = false))
        assertEquals(FocusAction.NONE, focusAction(AudioManager.AUDIOFOCUS_LOSS, playing = false, pausedByFocus = false))
    }

    @Test fun transientLossPausesSpeechEvenWhenDuckable() {
        assertEquals(FocusAction.PAUSE_TRANSIENT, focusAction(AudioManager.AUDIOFOCUS_LOSS_TRANSIENT, true, false))
        assertEquals(FocusAction.PAUSE_TRANSIENT, focusAction(AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK, true, false))
        assertEquals(FocusAction.NONE, focusAction(AudioManager.AUDIOFOCUS_LOSS_TRANSIENT, false, false))
    }

    @Test fun gainResumesOnlyWhatFocusPaused() {
        assertEquals(FocusAction.RESUME, focusAction(AudioManager.AUDIOFOCUS_GAIN, playing = false, pausedByFocus = true))
        // the person paused by hand: a later GAIN must not restart it
        assertEquals(FocusAction.NONE, focusAction(AudioManager.AUDIOFOCUS_GAIN, playing = false, pausedByFocus = false))
        assertEquals(FocusAction.NONE, focusAction(AudioManager.AUDIOFOCUS_GAIN, playing = true, pausedByFocus = true))
    }

    @Test fun permanentLossAfterTransientCancelsTheResume() {
        assertEquals(FocusAction.PAUSE_FOR_GOOD, focusAction(AudioManager.AUDIOFOCUS_LOSS, playing = false, pausedByFocus = true))
    }

    @Test fun screenOffLockOnlyOnEarpieceWithoutExternalOutput() {
        assertTrue(mayHoldProximityScreenOff(EarpieceRoute.EARPIECE, levelSupported = true, externalRouteActive = false))
        assertFalse(mayHoldProximityScreenOff(EarpieceRoute.EARPIECE, true, externalRouteActive = true))
        assertFalse(mayHoldProximityScreenOff(EarpieceRoute.SPEAKER, true, false))
        assertFalse(mayHoldProximityScreenOff(EarpieceRoute.DEFAULT, true, false))
        assertFalse(mayHoldProximityScreenOff(EarpieceRoute.EARPIECE, levelSupported = false, externalRouteActive = false))
    }
}
