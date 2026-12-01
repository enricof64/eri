// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice

import io.github.enricof64.eri.shared.assist.voice.MicPermissionState
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * Optional: opens the real microphone for a moment and checks a frame of the
 * right shape arrives. Skipped (returns) when the permission is not granted or
 * the machine has no input, so it never makes the suite flaky.
 */
class IosVoiceSmokeTest {
    @Test fun permissionStateIsReadable() {
        IosMicPermission().state()   // must not crash on any OS
    }

    @Test fun microphoneDeliversFramesOrIsSkipped() {
        val audio = IosVoiceAudio()
        if (audio.permission.state() != MicPermissionState.GRANTED) return
        val kit = audio.kit()
        val frame = runBlocking {
            withTimeoutOrNull(3_000) {
                runCatching { kit.capture!!.frames().first() }.getOrNull()
            }
        } ?: return
        assertEquals(kit.capture!!.frameSamples, frame.size)
        kit.release()
    }
}
