// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import android.app.ActivityManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.provider.AlarmClock

/** The Android side of [io.github.enricof64.eri.chat.conversation.PhoneTimer]: the Clock app's timer. */
object ClockTimer {
    /**
     * The process is in the foreground (one of our activities is visible).
     * Android blocks activity starts from the background WITHOUT an error, so
     * [start] is only honest when this is true (SPEC §33.4).
     */
    fun appInForeground(): Boolean = try {
        val info = ActivityManager.RunningAppProcessInfo()
        ActivityManager.getMyMemoryState(info)
        info.importance <= ActivityManager.RunningAppProcessInfo.IMPORTANCE_FOREGROUND
    } catch (e: RuntimeException) {
        false
    }

    /** Sets the Clock timer without opening the Clock app; null = done, else why not. */
    fun start(context: Context, seconds: Int, label: String?): String? {
        val intent = Intent(AlarmClock.ACTION_SET_TIMER)
            .putExtra(AlarmClock.EXTRA_LENGTH, seconds)
            .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        label?.let { intent.putExtra(AlarmClock.EXTRA_MESSAGE, it) }
        return try {
            context.startActivity(intent)
            null
        } catch (e: ActivityNotFoundException) {
            "no Clock app handles SET_TIMER"
        } catch (e: SecurityException) {
            "permission denied: ${e.message}"
        }
    }
}
