// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.history.HistoryConversation
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow

/** A conversation changed (new turn, renamed, pinned…) or disappeared. */
sealed interface ConversationChange {
    data class Updated(val conversation: HistoryConversation) : ConversationChange
    data class Deleted(val id: String) : ConversationChange
}

/**
 * Keeps the side panel and the open conversation in step without coupling the
 * two view models: whoever changes a conversation posts here, both listen.
 */
class ConversationBus {
    private val _changes = MutableSharedFlow<ConversationChange>(extraBufferCapacity = 32)
    val changes: SharedFlow<ConversationChange> = _changes.asSharedFlow()

    fun updated(c: HistoryConversation) { _changes.tryEmit(ConversationChange.Updated(c)) }
    fun deleted(id: String) { _changes.tryEmit(ConversationChange.Deleted(id)) }
}
