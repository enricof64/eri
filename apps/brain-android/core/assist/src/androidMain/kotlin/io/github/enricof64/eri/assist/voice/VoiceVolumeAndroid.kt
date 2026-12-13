// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice

import android.media.AudioAttributes
import io.github.enricof64.eri.shared.assist.voice.VoiceStream

/** The `AudioAttributes` usage of a [VoiceStream] (SPEC brain-assist §897). */
fun VoiceStream.toUsage(): Int = when (this) {
    VoiceStream.ASSISTANT -> AudioAttributes.USAGE_ASSISTANT
    VoiceStream.COMMUNICATION -> AudioAttributes.USAGE_VOICE_COMMUNICATION
}
