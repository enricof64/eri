// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.core.push

import android.app.Notification
import android.content.Context
import androidx.core.app.NotificationCompat
import androidx.core.graphics.drawable.IconCompat

/**
 * What a notification shows on the lock screen (SPEC §769): by default a generic line, with the real
 * title and text once the phone is unlocked. It is Android's own mechanism, the same one the Messaggi
 * app uses for a verification code: the notification is `VISIBILITY_PRIVATE` and carries a *public
 * version* that says only that something arrived. Whether the system shows the public version or
 * the full one on a locked phone is the user's choice in Android's «Lock screen → Notifications»
 * setting; the app can only ask for the private treatment.
 *
 * The server can ask for the full text on the lock screen (`lock: "public"` in the push,
 * `NOTIFY_LOCKSCREEN=full`); a work-space notification never does.
 */
object LockScreen {
    /** The generic line of the public version. */
    enum class Kind { GENERIC, APPROVAL }

    /**
     * Makes [b] private with a generic public version, or visible in full when [fullOnLock].
     * The public version borrows the channel, the small icon, the colour and the tap of [b]; it carries
     * no title, text or button of the real notification.
     */
    fun apply(context: Context, b: NotificationCompat.Builder, kind: Kind = Kind.GENERIC, fullOnLock: Boolean = false): NotificationCompat.Builder {
        if (fullOnLock) return b.setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
        val built = b.build()
        if (built.publicVersion != null) return b.setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
        val text = context.getString(
            if (kind == Kind.APPROVAL) R.string.notification_public_approval else R.string.notification_public_generic,
        )
        val label = context.applicationInfo.loadLabel(context.packageManager).toString()
        val pub = NotificationCompat.Builder(context, built.channelId ?: "")
            .setContentTitle(label)
            .setContentText(text)
            .setColor(built.color)
            .setContentIntent(built.contentIntent)
            .setAutoCancel(true)
            .setCategory(built.category)
        built.smallIcon?.let { pub.setSmallIcon(IconCompat.createFromIcon(context, it)) }
        return b.setVisibility(NotificationCompat.VISIBILITY_PRIVATE).setPublicVersion(pub.build())
    }

    /** True for the notification the system will hide on a locked phone (tests). */
    fun isPrivate(n: Notification): Boolean = n.visibility == Notification.VISIBILITY_PRIVATE && n.publicVersion != null
}
