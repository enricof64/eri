// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.voice

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/**
 * The one channel between the in-process player (`AudioPlaybackController`, which owns the
 * `MediaPlayer`) and [VoicePlaybackService] (which only keeps the process alive and shows the
 * MediaSession + notification). The controller publishes a [Snapshot] whenever play/pause/seek
 * changes (position is extrapolated by the system from `position + speed`, no ticking); the
 * service sends transport commands back through [commands].
 */
object VoicePlaybackBridge {
    data class Snapshot(val title: String?, val playing: Boolean, val positionMs: Int, val durationMs: Int, val speed: Float)

    interface Commands {
        fun play()
        fun pause()
        fun seekTo(positionMs: Int)
        fun stop()
    }

    private val _state = MutableStateFlow<Snapshot?>(null)
    val state: StateFlow<Snapshot?> = _state

    @Volatile var commands: Commands? = null

    fun publish(snapshot: Snapshot?) {
        _state.value = snapshot
    }
}
