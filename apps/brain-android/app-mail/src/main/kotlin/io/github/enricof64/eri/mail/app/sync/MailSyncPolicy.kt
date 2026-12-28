// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.sync

/** The rules of the periodic check, pure so the JVM tests pin them (the Android side is [MailSyncWorker]). */
object MailSyncPolicy {
    const val INTERVAL_MINUTES = 30L
    /** The check runs only while the app was opened within this window: a phone that stopped using the app stops paying for it. */
    const val ACTIVE_WINDOW_MS = 7L * 24 * 60 * 60 * 1000

    /** The periodic check is the fallback for a phone without push: the person's choice wins, else it is on only while push is not registered. */
    fun effectiveSyncOn(choice: Boolean?, pushRegistered: Boolean): Boolean = choice ?: !pushRegistered

    enum class Decision { RUN, STOP }

    fun decide(syncOn: Boolean, lastOpenedMs: Long, nowMs: Long, signedIn: Boolean): Decision = when {
        !syncOn || !signedIn -> Decision.STOP
        lastOpenedMs <= 0L || nowMs < lastOpenedMs || nowMs - lastOpenedMs > ACTIVE_WINDOW_MS -> Decision.STOP
        else -> Decision.RUN
    }

    /**
     * How many new unread conversations to announce, or null for nothing: only a rise since the last check (the first check only
     * remembers the number), and never when the push alert is registered (it announces the same mail) or notifications are off.
     */
    fun toAnnounce(last: Int?, now: Int, pushRegistered: Boolean, canNotify: Boolean): Int? {
        if (last == null || pushRegistered || !canNotify) return null
        return (now - last).takeIf { it > 0 }
    }

    private val UNREAD = Regex(""""total"\s*:\s*\{[^{}]*?"unread"\s*:\s*(\d{1,9})""")

    /** The unread count of `GET /v1/mail/inbox/counts` (`{"total": {"unread": N, ...}, ...}`), else null. */
    fun unreadOf(body: String): Int? = UNREAD.find(body)?.groupValues?.get(1)?.toIntOrNull()
}
