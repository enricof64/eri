// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.chatui.offline.PendingMessage
import kotlinx.coroutines.flow.StateFlow

/**
 * The queue of messages written without a connection (SPEC §392), as [ConversationViewModel] sees it: a message that can wait
 * is kept on the device from the moment it is sent, goes to the back of the queue when the server cannot be reached, and is
 * delivered one at a time when it answers again. The queue is what a host passes (`OfflineModel` on iOS); a host without one
 * (Android Chat today) passes nothing and the view model behaves as before: a message that cannot go is handed back to the composer.
 */
interface OfflineQueue {
    /** The messages to draw as «waiting to send», oldest first (the ones being sent through the chat are ordinary bubbles). */
    val pending: StateFlow<List<PendingMessage>>

    /** null = not known yet; false = the last call could not reach the server; true = it answered. */
    val reachable: StateFlow<Boolean?>

    /** A message may wait only when this holds (the iOS host says no while a work chat is acting: those are never queued). */
    fun accepts(): Boolean = true

    fun noteReachable(ok: Boolean)

    /** Sent through the chat: kept on disk until the server confirms it. */
    fun live(m: PendingMessage)

    /** The server confirmed, refused or stopped [turnId]: nothing to look up afterwards. */
    fun settled(turnId: String)

    /** The chat of a live message exists now. */
    fun adopt(turnId: String, conversationId: String)

    /** A page of [conversationId] was loaded: a live message it already holds is not looked up later. */
    fun reconcile(conversationId: String, messages: List<UiMessage>)

    /** Is there something waiting in this chat (or new chat [draftKey])? A new message then joins the back of the queue. */
    fun hasWaiting(conversationId: String?, draftKey: String?): Boolean

    /** Queued before a send is even tried (the server is known to be unreachable). */
    fun queue(m: PendingMessage)

    /** The message could not go: never sent ([sent] false) or maybe sent (it is looked up before it is sent again). */
    fun queue(m: PendingMessage, sent: Boolean, cause: Throwable)

    /** «Cancel» on a waiting message: its text comes back (null = it is being sent now). */
    fun cancel(turnId: String): String?

    /** «Retry» on a failed message, or «Send now» on a waiting one. */
    fun retry(turnId: String)

    fun flushNow()
}
