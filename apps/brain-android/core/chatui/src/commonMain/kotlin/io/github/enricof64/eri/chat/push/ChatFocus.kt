// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.push

import io.github.enricof64.eri.shared.push.ConversationFocus
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow

/**
 * What ERI Chat shows right now, for [ChatNotifier] (2026-10-19, no duplicate
 * notifications while chatting): the conversation on screen gets no system
 * notification, the screen reloads instead ([refresh]); another conversation
 * gets a toast, not a heads-up; opening a conversation clears its notification.
 */
object ChatFocus {
    val focus = ConversationFocus()
    private val _refresh = MutableSharedFlow<String>(extraBufferCapacity = 8)
    /** Conversations with news the screen should reload (a push that was not shown). */
    val refresh: SharedFlow<String> = _refresh.asSharedFlow()

    fun requestRefresh(conversationId: String) {
        _refresh.tryEmit(conversationId)
    }
}
