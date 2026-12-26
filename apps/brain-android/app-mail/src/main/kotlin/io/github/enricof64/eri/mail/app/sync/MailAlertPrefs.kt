// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.sync

import android.content.Context
import androidx.core.content.edit

/**
 * The few numbers the background check keeps: whether it is on (default ON), when the app was last opened, and the unread count it saw.
 * Numbers and a switch only: nothing from any mail, and nothing the sealed cache holds.
 */
class MailAlertPrefs(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("mail_alerts", Context.MODE_PRIVATE)

    var syncOn: Boolean
        get() = p.getBoolean("sync_on", true)
        set(v) = p.edit { putBoolean("sync_on", v) }

    var lastOpenedMs: Long
        get() = p.getLong("last_opened", 0L)
        set(v) = p.edit { putLong("last_opened", v) }

    /** The unread count of the last check; null before the first one. */
    var lastUnread: Int?
        get() = if (p.contains("last_unread")) p.getInt("last_unread", 0) else null
        set(v) = p.edit { if (v == null) remove("last_unread") else putInt("last_unread", v) }
}
