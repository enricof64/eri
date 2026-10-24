package io.github.enricof64.eri.tasks.push

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.net.toUri
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.tasks.MainActivity
import io.github.enricof64.eri.tasks.R

/**
 * ERI Task's notifications from the server (SPEC §36.9): «Lista «Casa»: Bob
 * ha aggiunto «latte»». The tap opens the list — or the task — in ERI Task.
 */
object TasksNotifier {
    private const val TAG = "TasksPush"

    /** Both channels exist from the first start (visible in Android settings); names follow the language. */
    fun createChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        TasksPushChannel.entries.forEach { ch ->
            val (name, desc) = when (ch) {
                TasksPushChannel.SHARED -> R.string.channel_shared to R.string.channel_shared_desc
                TasksPushChannel.REMINDERS -> R.string.channel_reminders to R.string.channel_reminders_desc
            }
            val importance = if (ch.importance == ChannelImportance.HIGH) NotificationManager.IMPORTANCE_HIGH
            else NotificationManager.IMPORTANCE_DEFAULT
            // on an existing channel only name and description change (Android keeps the user's importance)
            nm.createNotificationChannel(NotificationChannel(ch.id, context.getString(name), importance).apply {
                description = context.getString(desc)
            })
        }
    }

    fun hasPermission(context: Context): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    fun canNotify(context: Context): Boolean = hasPermission(context) && NotificationManagerCompat.from(context).areNotificationsEnabled()

    fun openIntent(context: Context, link: String, profileId: String?): Intent =
        Intent(Intent.ACTION_VIEW, link.toUri(), context, MainActivity::class.java)
            .putExtra(MainActivity.EXTRA_PROFILE, profileId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)

    fun show(context: Context, msg: PushMessage, profileId: String?, profileName: String?) {
        if (!canNotify(context)) {
            Log.i(TAG, "notification dropped: no permission or notifications off")
            return
        }
        val ch = TasksPushChannel.forMessage(msg.type)
        // only this app's own links: anything else opens the app
        val link = msg.deepLink?.takeIf { it.startsWith(TaskLink.ROOT) } ?: TaskLink.ROOT
        val id = (msg.notificationId ?: link + msg.body).hashCode()
        val pi = PendingIntent.getActivity(context, id, openIntent(context, link, profileId),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = NotificationCompat.Builder(context, ch.id)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(msg.title.ifBlank { context.getString(R.string.app_name) })
            .setContentText(msg.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(msg.body))
            .setSubText(profileName)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .setCategory(if (ch == TasksPushChannel.REMINDERS) NotificationCompat.CATEGORY_REMINDER else NotificationCompat.CATEGORY_SOCIAL)
            .setPriority(if (ch.importance == ChannelImportance.HIGH) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
        try {
            NotificationManagerCompat.from(context).notify(id, b.build())
        } catch (e: SecurityException) {
            Log.w(TAG, "notify refused: ${e.message}")
        }
    }
}
