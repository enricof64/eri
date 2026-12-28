// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.shared.nav.MailLink
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * A `brain://mail...` link that reached the app (the tap on a notification, or ERI Brain's handoff) and waits for the screens. It is only
 * held, never acted on here: the screens open the conversation once the app lock is open and a profile is signed in, so a link never
 * bypasses the lock. Same shape as the sign-in redirect holder.
 */
object MailLinkInbox {
    private val _pending = MutableStateFlow<MailLink?>(null)
    val pending: StateFlow<MailLink?> = _pending.asStateFlow()

    /** True = it was a mail link (taken). */
    fun offer(dataString: String?): Boolean {
        val link = MailLink.parse(dataString) ?: return false
        _pending.value = link
        return true
    }

    /** The screens took [link]. */
    fun consume(link: MailLink) { _pending.compareAndSet(link, null) }
}
