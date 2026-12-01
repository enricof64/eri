// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

/**
 * How a chat attaches again to a turn the server keeps answering after the socket closed (SPEC §16.8): the same tries
 * and the same pause on Android (`ConversationViewModel`) and iOS (`ChatHost`).
 */
object ReattachPolicy {
    const val TRIES = 3
    const val BACKOFF_MS = 1_000L

    /** The pause before try [attempt] (0 = the first one, no pause): 1 s, 2 s, 4 s… */
    fun pauseBeforeMs(attempt: Int): Long = if (attempt <= 0) 0L else BACKOFF_MS * (1L shl (attempt - 1))
}
