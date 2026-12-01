// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.incall

import android.annotation.SuppressLint
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.edit
import androidx.core.app.NotificationManagerCompat
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.data.RoleGate
import io.github.enricof64.eri.phone.domain.CrashLoop

/**
 * G1 (SPEC §189.23): a crash must never cost a call. Telecom restarts the process and hands
 * the calls back to `onCallAdded`, but if ERI crashes again at every start the person cannot
 * answer. So:
 * - the in-call path (InCallService, CallsRegistry, CallNotifications, InCallActivity) does
 *   not need [io.github.enricof64.eri.phone.PhoneContainer]; when the container fails to
 *   build, [containerError] is set and the rest of the app shows a safe screen;
 * - every crash while a call is live is counted (plain SharedPreferences, `commit()` before
 *   the process dies); two within 10 minutes = a crash loop: the in-call screen goes to its
 *   plain safe version (no orb, no Brain, no recorder) and a notification offers «Torna a
 *   Samsung Telefono» (the system's default-apps page).
 */
object SafeMode {
    private const val PREFS = "phone_safe_mode"
    private const val KEY = "crashes"
    private const val ID = 4105
    private const val TAG = "EriSafeMode"

    @Volatile var containerError: Throwable? = null

    private fun stamps(context: Context): List<Long> =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, "").orEmpty()
            .split(',').mapNotNull { it.toLongOrNull() }

    /** In a crash loop, or the container could not be built: the in-call screen is the plain one. */
    fun active(context: Context): Boolean = containerError != null || CrashLoop.looping(stamps(context), System.currentTimeMillis())

    /** Call once from Application.onCreate, before anything else. */
    fun install(context: Context) {
        val app = context.applicationContext
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { t, e ->
            runCatching {
                if (CallsRegistry.ui.value.isNotEmpty()) {
                    val v = CrashLoop.record(stamps(app), System.currentTimeMillis())
                    // commit = true: the process is about to die, apply() would be lost
                    app.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit(commit = true) { putString(KEY, v.joinToString(",")) }
                }
            }
            previous?.uncaughtException(t, e)
        }
    }

    /** A call came in after a crash loop: say it, with the way back to Samsung. */
    @SuppressLint("MissingPermission")
    fun warnIfLooping(context: Context) {
        if (!CrashLoop.looping(stamps(context), System.currentTimeMillis())) return
        Log.w(TAG, "crash loop during calls: safe in-call screen")
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        if (android.os.Build.VERSION.SDK_INT >= 33 && !nm.areNotificationsEnabled()) return
        val back = PendingIntent.getActivity(context, 9, RoleGate.manageDefaultsIntent(), PendingIntent.FLAG_IMMUTABLE)
        NotificationManagerCompat.from(context).notify(ID, NotificationCompat.Builder(context, CallNotifications.CH_MISSED)
            .setSmallIcon(R.drawable.ic_stat_call)
            .setContentTitle(context.getString(R.string.safe_title))
            .setContentText(context.getString(R.string.safe_body))
            .setStyle(NotificationCompat.BigTextStyle().bigText(context.getString(R.string.safe_body)))
            .addAction(0, context.getString(R.string.role_back), back)
            .setContentIntent(back).setAutoCancel(true).build())
    }

}
