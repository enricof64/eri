// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.shortcuts

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * A new chat asked for from outside the screen (SPEC §400): Siri, Spotlight or the Shortcuts app run an App Intent of ERI Chat, which
 * posts here and opens the app. Kept in memory only: the intent runs in the app's own process (no App Group, no extension), so the
 * request survives a cold start because the object lives as long as the process, and is gone with it. Android's twin is
 * `ChatRequestInbox` (share sheet → MainActivity).
 */
class LaunchRequest(
    /** What to ask in the new chat; blank = just an empty new chat. */
    val text: String,
    /** SPEC §471: the widget's microphone: a new chat that goes straight into the voice conversation. */
    val voice: Boolean = false,
    /** SPEC §809.5: `eri-chat://project/<pr_id>`: open that project's page instead of a new chat (ids only). */
    val projectId: String? = null,
)

object ChatLaunchInbox {
    /** Requests older than this are dropped unread (a request that waited behind a pairing screen for minutes is not a request anymore). */
    const val MAX_AGE_MS = 120_000L

    private class Entry(val request: LaunchRequest, val atMs: Long)

    private val entry = MutableStateFlow<Entry?>(null)
    private val _pending = MutableStateFlow<LaunchRequest?>(null)

    /** The request waiting for a chat screen, null = none. */
    val pending: StateFlow<LaunchRequest?> = _pending.asStateFlow()

    fun post(request: LaunchRequest, nowMs: Long = nowMillis()) {
        entry.value = Entry(request, nowMs)
        _pending.value = request
    }

    /** The waiting request, once; null when none or when it is too old. */
    fun take(nowMs: Long = nowMillis()): LaunchRequest? {
        val e = entry.value ?: return null
        entry.value = null
        _pending.value = null
        return e.request.takeIf { nowMs - e.atMs <= MAX_AGE_MS }
    }

    private fun nowMillis(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()
}
