// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.sync

import android.content.Context
import androidx.core.content.edit

/**
 * The few numbers the background check keeps: whether it is on (default ON, OFF once push is registered), when the app was last opened, and the unread count it saw.
 * Numbers and a switch only: nothing from any mail, and nothing the sealed cache holds.
 */
class MailAlertPrefs(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("mail_alerts", Context.MODE_PRIVATE)

    /** The person's own choice for the periodic check, or null while they never touched the switch. */
    val syncChoice: Boolean? get() = if (p.contains("sync_on")) p.getBoolean("sync_on", true) else null

    /** Whether the server push is registered on this phone (mirrored by the alert settings; a flag, nothing from any mail). */
    var pushRegistered: Boolean
        get() = p.getBoolean("push_registered", false)
        set(v) = p.edit { putBoolean("push_registered", v) }

    /** The periodic check is only a fallback: on by default, off by default once push is registered; the person's own choice always wins. */
    var syncOn: Boolean
        get() = MailSyncPolicy.effectiveSyncOn(syncChoice, pushRegistered)
        set(v) = p.edit { putBoolean("sync_on", v) }

    var lastOpenedMs: Long
        get() = p.getLong("last_opened", 0L)
        set(v) = p.edit { putLong("last_opened", v) }

    /** The unread count of the last check; null before the first one. */
    var lastUnread: Int?
        get() = if (p.contains("last_unread")) p.getInt("last_unread", 0) else null
        set(v) = p.edit { if (v == null) remove("last_unread") else putInt("last_unread", v) }

    /** Show the sender, the subject and the first line in the notification (default ON; off = a count only). A local choice of this phone. */
    var showPreview: Boolean
        get() = p.getBoolean("show_preview", true)
        set(v) = p.edit { putBoolean("show_preview", v) }
}
