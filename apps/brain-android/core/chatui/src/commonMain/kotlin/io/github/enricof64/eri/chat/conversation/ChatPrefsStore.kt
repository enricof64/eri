// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

/**
 * The per-user chat preferences cached on the device (SPEC §37.3): the server
 * is the source of truth (`GET/PUT /v1/app/chat/prefs`), the cache makes the
 * first frame right before it answers.
 */
interface ChatPrefsStore {
    /** null = never loaded on this device. */
    fun showThinking(): Boolean?
    fun setShowThinking(on: Boolean)
}

/** Process-only store (tests, previews). */
class MemoryChatPrefsStore(private var value: Boolean? = null) : ChatPrefsStore {
    override fun showThinking(): Boolean? = value
    override fun setShowThinking(on: Boolean) { value = on }
}

