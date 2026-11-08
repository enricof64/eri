package io.github.enricof64.eri.notes.push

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
import io.github.enricof64.eri.notes.MainActivity
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.shared.push.PushMessage

/** ERI Note's notifications from the server (SPEC §185). The tap opens the note, or the app. */
object NotesNotifier {
    private const val TAG = "NotesPush"

    /** The channel exists from the first start (visible in Android settings); its name follows the language. */
    fun createChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel(NotesPushChannel.ID, context.getString(R.string.channel_notes),
            NotificationManager.IMPORTANCE_DEFAULT).apply { description = context.getString(R.string.channel_notes_desc) })
    }

    fun hasPermission(context: Context): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    fun canNotify(context: Context): Boolean = hasPermission(context) && NotificationManagerCompat.from(context).areNotificationsEnabled()

    fun show(context: Context, msg: PushMessage, profileId: String?, profileName: String?) {
        if (!canNotify(context)) {
            Log.i(TAG, "notification dropped: no permission or notifications off")
            return
        }
        // only this app's own links: anything else opens the app
        val link = msg.deepLink?.takeIf { NoteLink.parse(it) != null } ?: NoteLink.ROOT
        val id = (msg.notificationId ?: link + msg.body).hashCode()
        val open = Intent(Intent.ACTION_VIEW, link.toUri(), context, MainActivity::class.java)
            .putExtra(MainActivity.EXTRA_PROFILE, profileId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val pi = PendingIntent.getActivity(context, id, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = NotificationCompat.Builder(context, NotesPushChannel.ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(msg.title.ifBlank { context.getString(R.string.app_name) })
            .setContentText(msg.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(msg.body))
            .setSubText(profileName)
            .setContentIntent(pi)
            .setAutoCancel(true)
        try {
            NotificationManagerCompat.from(context).notify(id, b.build())
        } catch (e: SecurityException) {
            Log.w(TAG, "notify refused: ${e.message}")
        }
    }
}
