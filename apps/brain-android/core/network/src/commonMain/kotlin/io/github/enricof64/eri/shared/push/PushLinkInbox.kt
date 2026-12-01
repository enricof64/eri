// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.push

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * A `brain://` link from a tapped push notification, waiting for the screen that opens it (iOS, SPEC §460):
 * the system delivers the tap to the app delegate, possibly before any Compose screen exists. Memory only;
 * only a `brain://` link is accepted, and a link older than [MAX_AGE_MS] is dropped unread.
 */
object PushLinkInbox {
    const val MAX_AGE_MS = 120_000L

    private var postedAt = 0L
    private val _pending = MutableStateFlow<String?>(null)
    val pending: StateFlow<String?> = _pending.asStateFlow()

    fun post(link: String?, nowMs: Long) {
        val l = link?.trim()?.takeIf { it.startsWith("brain://") && it.length <= 200 && it.none { c -> c.isISOControl() } } ?: return
        postedAt = nowMs
        _pending.value = l
    }

    /** The waiting link, once; null when none or too old. */
    fun take(nowMs: Long): String? {
        val l = _pending.value ?: return null
        _pending.value = null
        return l.takeIf { nowMs - postedAt in 0..MAX_AGE_MS }
    }
}
