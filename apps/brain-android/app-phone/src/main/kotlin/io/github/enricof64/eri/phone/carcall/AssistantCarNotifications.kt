// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.carcall

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.Person
import io.github.enricof64.eri.phone.MainActivity
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.shared.model.AssistantNames

/** The notifications of the assistant's Telecom call: the ongoing one (with hang-up) and «finish the setup» when it could not start. */
internal object AssistantCarNotifications {
    const val ID_ONGOING = 7301
    private const val ID_SETUP = 7302
    private const val CHANNEL = "assistant_car_call"

    private fun channel(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, ctx.getString(R.string.assistant_car_channel), NotificationManager.IMPORTANCE_LOW))
    }

    fun ongoing(ctx: Context, name: String, hangUp: Intent): Notification {
        channel(ctx)
        val pi = PendingIntent.getService(ctx, 0, hangUp, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val who = Person.Builder().setName(AssistantNames.isolate(name)).build()
        return NotificationCompat.Builder(ctx, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_call).setOngoing(true)
            .setStyle(NotificationCompat.CallStyle.forOngoingCall(who, pi))
            .setCategory(NotificationCompat.CATEGORY_CALL).build()
    }

    fun needsSetup(ctx: Context, name: String) {
        runCatching {
            channel(ctx)
            val open = PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)
            val n = NotificationCompat.Builder(ctx, CHANNEL).setSmallIcon(R.drawable.ic_stat_call)
                .setContentTitle(ctx.getString(R.string.assistant_car_setup_title, AssistantNames.isolate(name)))
                .setContentText(ctx.getString(R.string.assistant_car_setup_body))
                .setContentIntent(open).setAutoCancel(true).build()
            ctx.getSystemService(NotificationManager::class.java).notify(ID_SETUP, n)
        }
    }
}
