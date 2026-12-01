// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.push

import io.github.enricof64.eri.shared.push.ConversationFocus

/**
 * Whether ERI Brain is on screen, for [Notifier]: an activity of the app, the
 * Assist pill or the ERI screen. Then a push about a conversation or about the
 * Assist is only a toast, never a heads-up. Brain shows no chat conversation
 * itself (that is ERI Chat), and the pill shows only its own live turns (which
 * the server never pushes), so nothing here is dropped outright: an offline
 * queued answer (`brain://eri`) still reaches the user while the pill is open.
 */
object BrainFocus {
    val focus = ConversationFocus()
    private var activities = 0
    private var pill = false
    private var assistScreen = false

    @Synchronized fun activityStarted(started: Boolean) {
        activities = maxOf(0, activities + if (started) 1 else -1)
        update()
    }

    /** The Assist pill (BrainAssistSession) is on screen. */
    @Synchronized fun pillShown(shown: Boolean) {
        pill = shown
        if (shown) onAssistShown?.invoke()
        update()
    }

    /** The ERI screen of the app (AssistScreen) is on screen. */
    @Synchronized fun assistScreenShown(shown: Boolean) {
        assistScreen = shown
        if (shown) onAssistShown?.invoke()
        update()
    }

    /** The Assist (pill or ERI screen) came on screen: its notification is read (set by the Application). */
    @Volatile var onAssistShown: (() -> Unit)? = null

    private fun update() {
        focus.setForeground(activities > 0 || pill || assistScreen)
    }
}
