// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.push

/**
 * What a notification still in the drawer stands for. The apps stamp it in the notification's extras when they post it, because the
 * Android id cannot be turned back into a conversation or an archive row (it is a hash, and a turn id wins over the archive id).
 * A notification without a [key] and without an [archiveId] is not ours to clear (foreground services, downloads, calls).
 */
data class PostedNotification(
    val id: Int,
    val tag: String?,
    /** `System.currentTimeMillis()` when it was posted. */
    val postTime: Long,
    /** The conversation (`NotificationGate.conversationKey`) or `code:<session>` it is about. */
    val key: String? = null,
    /** The row of the server's notification archive (`PushMessage.notificationId`). */
    val archiveId: String? = null,
)

/**
 * Which notifications in the drawer must go because the thing they announce was read (the launcher badge counts what stays there:
 * Samsung One UI shows one number per app, whatever the app itself thinks is unread). Pure: the Android side only lists and cancels.
 */
object NotificationSweep {
    /**
     * Archive rows read or deleted in the app: [ids], or every one when null. Only those posted at or before [cutoff] (when the
     * request left): a push that arrives while the request is in flight is news, not read.
     */
    fun archiveRead(active: List<PostedNotification>, ids: Set<String>?, cutoff: Long): List<PostedNotification> =
        active.filter { it.archiveId != null && it.postTime <= cutoff && (ids == null || it.archiveId in ids) }

    /**
     * The server's unread list ([unreadIds], [complete] = it is the whole list, no further page) against the drawer: nothing unread
     * clears every archive notification; a complete list clears those not in it; a partial one cannot say, so it clears nothing.
     */
    fun archiveAgainstUnread(active: List<PostedNotification>, unreadIds: Set<String>, complete: Boolean, cutoff: Long): List<PostedNotification> =
        when {
            unreadIds.isEmpty() -> archiveRead(active, null, cutoff)
            complete -> active.filter { it.archiveId != null && it.postTime <= cutoff && it.archiveId !in unreadIds }
            else -> emptyList()
        }

    /** One conversation (or `code:<session>`) the user looked at. */
    fun conversationOpened(active: List<PostedNotification>, key: String): List<PostedNotification> =
        active.filter { it.key == key }

    /**
     * The list of conversations the app shows ([known]) with the ones it shows as unread ([unread]): a notification about a
     * conversation that is listed and not unread is stale (read here, or on another device of this profile, since the last push).
     * A conversation not in the list says nothing (older than the page, or not a chat: `code:<session>`).
     */
    fun conversationsRead(active: List<PostedNotification>, known: Set<String>, unread: Set<String>): List<PostedNotification> =
        active.filter { it.key != null && it.key in known && it.key !in unread }

    /** What an approval answer does to the drawer: the request and its outcome are the same notification, nothing else is left. */
    const val OUTCOME_TIMEOUT_MS: Long = 10 * 60 * 1000L
}
