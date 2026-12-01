// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel

/**
 * The queue of messages written without a connection, as a host that has a [ConversationViewModel] and no `ChatHost` uses it
 * (ERI Chat on Android, SPEC §767). The queue itself, its disk store and its delivery are iOS' [OfflineModel] (SPEC §392), not a copy:
 * this class is only what `ChatHost` does around it — tell the chat on screen that its message arrived, pick the waiting messages of the
 * open chat, give a cancelled text back to the composer — so the two phones behave the same and draw the same bubbles ([PendingController]).
 *
 * One per profile and one for the whole process, never one per screen: a second delivery loop over the same store would send twice.
 * Everything runs on the scope [model] was given, which must be the main thread (the store is not thread-safe, on purpose).
 */
class ChatQueue(val model: OfflineModel, private val store: PendingStore) : PendingController {
    private var vm: ConversationViewModel? = null

    /** The list of chats must be read again (a chat started offline now exists, or has a new message); set by the screen that draws the list. */
    var refreshList: (() -> Unit)? = null

    init {
        model.listener = OfflineListener { cid, key -> delivered(cid, key) }
    }

    /** Reads the queue from disk; what was in flight when the app closed is looked up before it is sent again. Call once. */
    fun start() = model.start()

    /** The chat on screen is [vm] now (the personal chat of this profile): its messages and the new chat it may have are the ones drawn. */
    fun attach(vm: ConversationViewModel) { this.vm = vm }

    fun detach(vm: ConversationViewModel) { if (this.vm === vm) this.vm = null }

    /** Of [all], the messages waiting in the chat of [s]: the open conversation, or the new chat that was started offline and has no id yet. */
    fun pendingHere(all: List<PendingMessage>, s: ConversationState): List<PendingMessage> {
        val key = vm?.draftKey
        return all.filter { m -> if (s.conversation != null) m.conversationId == s.conversation.id else m.draftKey != null && m.draftKey == key }
    }

    /** A queued message is on the server: the chat that holds it shows it (and the answer), the list shows the chat. */
    private fun delivered(conversationId: String, draftKey: String?) {
        val v = vm
        if (v != null) {
            val s = v.state.value
            val here = s.conversation?.id == conversationId || (s.conversation == null && draftKey != null && draftKey == v.draftKey)
            if (here && !s.busy) { if (s.conversation == null) v.open(conversationId) else v.reload() }
        }
        refreshList?.invoke()
    }

    /** The phone's own network came or went (Android's reachability rule): going away is known at once; coming back sends what waits. */
    fun networkChanged(up: Boolean) {
        model.noteReachable(up)
        if (up) model.flushNow()
    }

    /** The screen came to the front, or this profile is the active one again: send what waits. */
    fun onForeground() { model.flushNow() }

    override fun cancelPending(turnId: String) {
        val text = model.cancel(turnId) ?: return
        vm?.setDraft(text)
    }

    override fun retryPending(turnId: String) { model.retry(turnId) }

    override fun sendPendingNow() { model.flushNow() }

    /** How many messages still wait (the logout asks before it throws them away). */
    fun count(): Int = store.all().count { it.visible }

    /** The profile is gone: its waiting messages go with it (they must never be sent to another account). */
    fun clear() { model.close(); store.clear() }

    fun close() { model.close() }
}
