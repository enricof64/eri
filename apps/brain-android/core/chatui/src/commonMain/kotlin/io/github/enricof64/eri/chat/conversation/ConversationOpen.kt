// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

/**
 * «Opening conversation X», as one explicit state machine (derived from the
 * view model's state and the tapped id, so it cannot drift from it):
 *
 *  - [Opening]: X was tapped; the pane shows X's header at once and either X's
 *    cached messages ([Opening.fromCache]) or a skeleton with the final metrics.
 *  - [Ready]: X's page arrived (network, or the offline copy).
 *  - [Failed]: X could not be loaded and nothing is cached.
 *
 * Whatever the phase, the state never carries another conversation's messages
 * once X was tapped (the view model replaces it synchronously and ignores late
 * answers for any other id).
 */
sealed interface OpenPhase {
    val id: String
    data class Opening(override val id: String, val fromCache: Boolean) : OpenPhase
    data class Ready(override val id: String) : OpenPhase
    data class Failed(override val id: String, val error: String) : OpenPhase

    companion object {
        /** The phase of [target] given [state]; null = no conversation was tapped (new chat / nothing open). */
        fun of(target: String?, state: ConversationState): OpenPhase? {
            if (target == null) return null
            val err = state.error
            return when {
                err != null && state.conversation?.id == target -> Failed(target, err)
                err != null && state.conversation == null -> Failed(target, err)
                state.loading -> Opening(target, fromCache = state.messages.isNotEmpty())
                state.conversation?.id == target -> Ready(target)
                else -> Opening(target, fromCache = false)
            }
        }
    }
}

/**
 * Debug-only trace of a conversation switch (state sequence + time since the
 * tap, and the first frame with content). Silent unless [sink] is set, which
 * the application does only in debuggable builds: `adb logcat -s EriOpen`.
 */
object OpenTrace {
    @kotlin.concurrent.Volatile var sink: ((String) -> Unit)? = null
    private var t0 = kotlin.time.TimeSource.Monotonic.markNow()

    fun start(event: String) {
        if (sink == null) return
        t0 = kotlin.time.TimeSource.Monotonic.markNow()
        sink?.invoke("+0.0ms $event")
    }

    fun mark(event: String) {
        val out = sink ?: return
        val tenths = (t0.elapsedNow().inWholeMicroseconds / 100.0).let { kotlin.math.round(it) } / 10.0
        out("+${tenths}ms $event")
    }
}
