// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

/**
 * Shares from other apps that wait to become chats (ERI Chat on iOS, SPEC §470). A share leaves the queue only once the chat took it:
 * a turn that started, a paid-model question that now holds the text, or the composer that now has the text and the files. A share that
 * could not even be handed over stays where it is, so nothing the person shared is lost, and the shares behind it wait their turn.
 */
class ShareDelivery<T> {
    private val waiting = ArrayDeque<T>()

    /** How many shares still wait. */
    val size: Int get() = waiting.size

    /** Puts [items] at the back, in the order given. */
    fun add(items: List<T>) { waiting.addAll(items) }

    /**
     * Hands the shares over one at a time, in order. [open] makes the chat for a share and sends it; it answers true when the turn started.
     * When it answers false, [settle] runs for that share ([choicePending]: the chat asks the person something first and already holds
     * the text; otherwise the share must go into the composer) and delivery stops: the next share would replace that chat.
     * Returns how many turns started.
     */
    fun deliver(open: (T) -> Boolean, choicePending: () -> Boolean, settle: (T, choicePending: Boolean) -> Unit): Int {
        var started = 0
        while (waiting.isNotEmpty()) {
            val item = waiting.removeFirst()
            if (open(item)) { started++; continue }
            settle(item, choicePending())
            break
        }
        return started
    }
}
