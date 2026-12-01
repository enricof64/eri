// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.core.push

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.PostedNotification

/** Notification plumbing every app of the family repeats. */
object AppNotifications {
    /** One channel to create: ids never change once shipped (Android keeps the user's settings on them). */
    data class Channel(val id: String, val name: String, val description: String, val importance: ChannelImportance)

    fun importanceOf(i: ChannelImportance): Int = when (i) {
        ChannelImportance.HIGH -> NotificationManager.IMPORTANCE_HIGH
        ChannelImportance.DEFAULT -> NotificationManager.IMPORTANCE_DEFAULT
    }

    /** Creates (or renames) the channels; on an existing channel Android only changes name and description. */
    fun createChannels(context: Context, channels: List<Channel>) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        channels.forEach { ch ->
            nm.createNotificationChannel(NotificationChannel(ch.id, ch.name, importanceOf(ch.importance)).apply {
                description = ch.description
            })
        }
    }

    /**
     * POST_NOTIFICATIONS exists only from Android 13: before, the permission is
     * implicit, and `checkSelfPermission` on an unknown permission would say
     * DENIED — on Android 12 (minSdk 31) no notification would ever go out.
     */
    fun hasPermission(context: Context): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    fun canNotify(context: Context): Boolean =
        hasPermission(context) && NotificationManagerCompat.from(context).areNotificationsEnabled()

    /**
     * Posts [b] as notification [id]; a refusal (permission revoked meanwhile) is logged, not thrown.
     * The apps declare POST_NOTIFICATIONS and check [canNotify] first.
     */
    @SuppressLint("MissingPermission")
    fun post(context: Context, id: Int, b: NotificationCompat.Builder, logTag: String) {
        try {
            NotificationManagerCompat.from(context).notify(id, b.build())
        } catch (e: SecurityException) {
            Log.w(logTag, "notify refused: ${e.message}")
        }
    }

    /** Extras stamped on a notification: what it stands for (see [PostedNotification]). Only stamped ones are ever swept. */
    const val EXTRA_KEY = "io.github.enricof64.eri.notif.key"
    const val EXTRA_ARCHIVE = "io.github.enricof64.eri.notif.archive"

    /** Marks [b] as the notification of a conversation / Code session ([key]) and/or of an archive row ([archiveId]). */
    fun stamp(b: NotificationCompat.Builder, key: String?, archiveId: String?): NotificationCompat.Builder {
        if (key == null && archiveId == null) return b
        return b.addExtras(android.os.Bundle().apply {
            key?.let { putString(EXTRA_KEY, it) }
            archiveId?.let { putString(EXTRA_ARCHIVE, it) }
        })
    }

    /** The stamped notifications of this app still in the drawer. Nothing else (foreground services, downloads, calls) is listed. */
    fun posted(context: Context): List<PostedNotification> {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return emptyList()
        return nm.activeNotifications.mapNotNull { sbn ->
            val x = sbn.notification.extras
            val key = x.getString(EXTRA_KEY)
            val archive = x.getString(EXTRA_ARCHIVE)
            if (key == null && archive == null) null else PostedNotification(sbn.id, sbn.tag, sbn.postTime, key, archive)
        }
    }

    /**
     * Cancels what [pick] chooses among [posted]; the count. Android drops the automatic group summary with the last child, and the
     * launcher badge follows the drawer, so a read item stops counting here.
     */
    fun sweep(context: Context, pick: (List<PostedNotification>) -> List<PostedNotification>): Int {
        val nm = NotificationManagerCompat.from(context)
        val list = try { pick(posted(context)) } catch (e: SecurityException) { return 0 }
        list.forEach { nm.cancel(it.tag, it.id) }
        return list.size
    }

    /**
     * [post] for the notifications that carry the person's own content (answers, approvals, lists, notes):
     * private on the lock screen with a generic public version ([LockScreen]), unless the server asked
     * for the full text ([fullOnLock], `lock: "public"`).
     */
    fun postLocked(
        context: Context, id: Int, b: NotificationCompat.Builder, logTag: String,
        kind: LockScreen.Kind = LockScreen.Kind.GENERIC, fullOnLock: Boolean = false,
    ) = post(context, id, LockScreen.apply(context, b, kind, fullOnLock), logTag)
}
