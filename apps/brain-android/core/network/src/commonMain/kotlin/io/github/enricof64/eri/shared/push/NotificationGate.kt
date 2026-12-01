// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.push

import io.github.enricof64.eri.shared.nav.ChatLink
import kotlin.concurrent.Volatile

/** What to do with a push that arrives while the app may be on screen. */
enum class NotifyDecision {
    /** App in the background: a normal system notification. */
    SHOW,
    /** App on screen but on another conversation/screen: an in-app cue only, no heads-up. */
    IN_APP,
    /** The user is looking at that very conversation: nothing (the screen refreshes itself). */
    SUPPRESS,
}

/**
 * No duplicate notifications while chatting (2026-10-19): a reply to the
 * conversation on screen must not also pop up as a system notification, and
 * the same message delivered twice (ntfy redelivery, two sources) must not
 * stack. Pure rules; the apps keep one [ConversationFocus] per process.
 */
object NotificationGate {
    /** Key of the Assist (pill / ERI screen) in [ConversationFocus.viewing]. */
    const val ASSIST_KEY = "eri"

    /** Only pushes about a conversation are gated: alerts, reminders, jobs always notify. */
    fun decide(conversationKey: String?, foreground: Boolean, viewing: String?): NotifyDecision = when {
        conversationKey == null || !foreground -> NotifyDecision.SHOW
        conversationKey != null && conversationKey == viewing -> NotifyDecision.SUPPRESS
        else -> NotifyDecision.IN_APP
    }

    /**
     * The conversation a push is about: `brain://chat/<id>` (also with `?space=`),
     * or [ASSIST_KEY] for an answer of the Assist (`brain://eri`). Null: anything else.
     */
    fun conversationKey(deepLink: String?): String? =
        ChatLink.conversationId(deepLink) ?: deepLink?.takeIf { it == "brain://eri" || it.startsWith("brain://eri?") }?.let { ASSIST_KEY }

    /**
     * One notification per conversation (a new answer replaces the previous
     * one, and opening the chat clears it); otherwise per turn/notification.
     * Null: no stable id (the caller picks a fresh one).
     */
    fun notificationId(msg: PushMessage): Int? =
        conversationKey(msg.deepLink)?.let { conversationNotificationId(it) }
            ?: codeKey(msg.deepLink)?.let { conversationNotificationId(it) }
            ?: msg.turnId?.hashCode() ?: msg.notificationId?.hashCode()

    /** `code:<session>` for `brain://code/<session>`: every run of a session replaces the previous notification (it used to stack, one per turn). */
    fun codeKey(deepLink: String?): String? = ChatLink.codeSessionId(deepLink)?.let { "code:$it" }

    /** What a notification of [msg] stands for in the drawer ([PostedNotification.key]); null when it is about no conversation. */
    fun stampKey(msg: PushMessage): String? = conversationKey(msg.deepLink) ?: codeKey(msg.deepLink)

    fun conversationNotificationId(key: String): Int = ("conversation:$key").hashCode()

    /** Identity of one delivery, to drop the same message arriving twice. Null: cannot tell. */
    fun dedupeKey(msg: PushMessage): String? =
        msg.notificationId?.let { "n:$it" } ?: msg.turnId?.let { "t:$it:${msg.type}" }
}

/**
 * What this app process shows right now: in the foreground or not, and which
 * conversation (or [NotificationGate.ASSIST_KEY]) is on screen. [onOpened]
 * runs when a conversation becomes visible: the app clears its notification.
 */
class ConversationFocus {
    @Volatile var foreground: Boolean = false
        private set
    @Volatile var viewing: String? = null
        private set
    @Volatile var onOpened: ((String) -> Unit)? = null

    fun setForeground(on: Boolean) {
        foreground = on
        if (on) viewing?.let { onOpened?.invoke(it) }
    }

    /** [key] on screen (null: none). */
    fun setViewing(key: String?) {
        viewing = key
        if (foreground && key != null) onOpened?.invoke(key)
    }

    /** [key] left the screen (only if it is still the one shown). */
    fun leave(key: String) {
        if (viewing == key) viewing = null
    }

    fun decide(deepLink: String?): NotifyDecision =
        NotificationGate.decide(NotificationGate.conversationKey(deepLink), foreground, viewing)
}

/** The last [capacity] delivery keys: [firstTime] is false for a repeat. Not thread-safe: callers lock. */
class RecentPushes(private val capacity: Int = 64) {
    private val keys = ArrayDeque<String>()

    fun firstTime(key: String?): Boolean {
        if (key == null) return true
        if (key in keys) return false
        keys.addLast(key)
        while (keys.size > capacity) keys.removeFirst()
        return true
    }
}
