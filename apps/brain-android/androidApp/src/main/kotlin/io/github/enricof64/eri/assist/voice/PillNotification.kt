// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice

import io.github.enricof64.eri.shared.profile.assistantSentenceName
import io.github.enricof64.eri.containerOrNull
import android.app.Notification
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.drawable.Icon
import android.os.Build
import android.os.Bundle
import io.github.enricof64.eri.MainActivity
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.core.designsystem.R as DS

/**
 * The ongoing notification of the pill (microphone open, [VoiceCaptureService]).
 *
 * Status bar: the small icon is the ERI orb v2 silhouette. Android (One UI
 * included) draws it as a white alpha mask; the orb's colours go where the
 * system keeps them: the accent ([Notifier.ORB_ACCENT]) and the large icon in
 * the shade.
 *
 * Android 16+: it asks to be a promoted ongoing notification ("Live Update":
 * chip in the status bar with [CHIP_TEXT], on One UI the Now Bar on the lock
 * screen). The request is the public extra `android.requestPromotedOngoing`
 * (`Notification.EXTRA_REQUEST_PROMOTED_ONGOING`, what
 * `NotificationCompat.Builder.setRequestPromotedOngoing` writes); the system
 * grants it only to a notification that qualifies (ongoing, with a title, a
 * standard style, not colorized) and while the user allows "Live updates" for
 * the app (POST_PROMOTED_NOTIFICATIONS). Older Android ignores both.
 */
object PillNotification {
    const val CHIP_TEXT = "ERI"
    const val EXTRA_REQUEST_PROMOTED_ONGOING = "android.requestPromotedOngoing"
    private const val API_PROMOTED = 36

    fun build(context: Context, channel: String): Notification {
        val text = "Il microfono è aperto finché la conversazione è in corso"
        val open = PendingIntent.getActivity(
            context, 4207,
            Intent(Intent.ACTION_VIEW, android.net.Uri.parse("brain://eri"), context, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val b = Notification.Builder(context, channel)
            .setSmallIcon(DS.drawable.ic_stat_eri_orb)
            .setColor(Notifier.ORB_ACCENT)
            .setLargeIcon(Icon.createWithResource(context, DS.drawable.eri_orb_color))
            .setContentTitle(context.getString(io.github.enricof64.eri.R.string.pill_notif_title, (context.containerOrNull?.profiles?.assistantSentenceName() ?: "ERI")))
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_SERVICE)
        if (Build.VERSION.SDK_INT >= API_PROMOTED) {
            b.setShortCriticalText(CHIP_TEXT)
            b.addExtras(Bundle().apply { putBoolean(EXTRA_REQUEST_PROMOTED_ONGOING, true) })
        }
        return b.build()
    }
}
