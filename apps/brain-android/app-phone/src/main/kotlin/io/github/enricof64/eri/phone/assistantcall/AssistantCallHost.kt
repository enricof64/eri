// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.assistantcall

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Where the live assistant call is published. The owner is the foreground service (`AssistantCarCallService`: socket, microphone,
 * audio focus); the call screen only observes [current] and renders it, so it can be destroyed and recreated (rotation, folding,
 * process trimming of the UI) without touching the call. Same process, so a plain holder is enough.
 */
object AssistantCallHost {
    private val _current = MutableStateFlow<AssistantCall?>(null)
    val current: StateFlow<AssistantCall?> = _current.asStateFlow()

    /** The wall-clock start of the running call (for the notification's chronometer). */
    @Volatile var startedAtMs: Long = 0L
        private set

    internal fun publish(call: AssistantCall, now: Long = System.currentTimeMillis()) { startedAtMs = now; _current.value = call }
    internal fun clear(call: AssistantCall) { if (_current.value === call) _current.value = null }
}
