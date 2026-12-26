// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

/**
 * Shares from other apps that become chats (ERI Chat on iOS, SPEC §470). The platform's inbox is the queue ([next] hands over the oldest share
 * that waits, [done] removes it): a share is removed only once the chat took it, that is a turn that started, or its text and files now sit in
 * the composer (or in the paid-model question). So nothing is lost on a failed send, a profile switch or a kill of the app.
 *
 * A share that did not start a turn leaves its chat on screen with something the person has not sent yet. The queue then BLOCKS: the next share
 * would open a new chat and wipe that composer. It goes on after [unblock], called when that chat has started a turn or the person left it.
 */
class ShareDelivery<T>(private val next: () -> T?, private val done: (T) -> Unit) {
    /** A share is waiting in a composer, unsent: nothing else is opened until [unblock]. */
    var blocked: Boolean = false
        private set

    fun unblock() { blocked = false }

    /**
     * Hands shares over one at a time, in order, until the inbox is empty or a share could not start. [open] makes the chat for a share and
     * sends it; true = the turn started. When it answers false, [settle] runs (`choicePending`: the chat asks the person something first and holds
     * the text; otherwise nothing holds it): it must put the text in the composer. Returns how many turns started.
     */
    fun pump(open: (T) -> Boolean, choicePending: () -> Boolean, settle: (T, choicePending: Boolean) -> Unit): Int {
        var started = 0
        while (!blocked) {
            val item = next() ?: break
            if (open(item)) { started++; done(item); continue }
            settle(item, choicePending())
            done(item)
            blocked = true
        }
        return started
    }
}
