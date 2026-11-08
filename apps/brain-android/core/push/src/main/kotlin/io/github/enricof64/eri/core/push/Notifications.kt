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
}
