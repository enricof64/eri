// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PersistableBundle
import android.widget.Toast
import androidx.work.Data
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import io.github.enricof64.eri.messaggi.R
import java.util.concurrent.TimeUnit

/**
 * Copies a verification code to the clipboard and takes it back a minute later.
 *
 * The code is never logged, never put in an analytics event, never sent anywhere: it exists in the notification, the
 * clipboard and this process's memory, and nowhere else.
 *
 *  - The clip is marked sensitive (`ClipDescription.EXTRA_IS_SENSITIVE`, Android 13+), so the system's own «copied»
 *    preview shows dots instead of the digits.
 *  - After [CLEAR_DELAY_MS] the clipboard is emptied — but only if it is still OUR clip. An app that is not in the
 *    foreground cannot read the clipboard text on Android 10+, so «still the same code» cannot be checked by comparing
 *    text; it is checked on the clip description's creation time, which the system lets the clip's owner read, plus the
 *    text itself when readable. When the clip cannot be read at all the person has copied something else since, and
 *    nothing is cleared.
 *  - Two timers on purpose: a [Handler] (exact, but dies with the process) and a WorkManager job (survives it, a little
 *    later). Whichever fires second finds the clipboard already different and does nothing.
 */
internal object OtpClipboard {
    const val CLEAR_DELAY_MS = 60_000L
    private const val LABEL = "verification code"
    private const val KEY_STAMP = "stamp"

    /** What a clear decision needs about the clipboard NOW; `null` means «not readable / empty». */
    internal data class ClipSnapshot(val stamp: Long, val text: String?)

    /** Pure rule: clear only a clip we can prove is ours. */
    internal fun shouldClear(now: ClipSnapshot?, copiedStamp: Long, copiedCode: String?): Boolean {
        if (now == null) return false
        if (now.stamp != copiedStamp) return false
        // readable text that is no longer the code (stamps can collide on a coarse clock): leave it alone
        if (copiedCode != null && now.text != null && now.text != copiedCode) return false
        return true
    }

    /** Copies [code], tells the person briefly, and schedules the clear. */
    fun copy(context: Context, code: String) {
        val app = context.applicationContext
        val clipboard = app.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val clip = ClipData.newPlainText(LABEL, code)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            clip.description.extras = PersistableBundle().apply { putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true) }
        }
        clipboard.setPrimaryClip(clip)
        val stamp = clip.description.timestamp
        Toast.makeText(app, app.getString(R.string.otp_copied_toast), Toast.LENGTH_SHORT).show()
        Handler(Looper.getMainLooper()).postDelayed({ clearIfStillOurs(app, stamp, code) }, CLEAR_DELAY_MS)
        WorkManager.getInstance(app).enqueue(
            OneTimeWorkRequestBuilder<ClearWorker>()
                .setInitialDelay(CLEAR_DELAY_MS, TimeUnit.MILLISECONDS)
                .setInputData(Data.Builder().putLong(KEY_STAMP, stamp).build())
                .build(),
        )
    }

    /** Empties the clipboard when it still holds the clip created at [stamp]. [code] is only a second check. */
    fun clearIfStillOurs(context: Context, stamp: Long, code: String?): Boolean {
        val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return false
        val description = runCatching { clipboard.primaryClipDescription }.getOrNull()
        val now = description?.let {
            val text = runCatching { clipboard.primaryClip?.getItemAt(0)?.text?.toString() }.getOrNull()
            ClipSnapshot(it.timestamp, text)
        }
        if (!shouldClear(now, stamp, code)) return false
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            clipboard.clearPrimaryClip()
        } else {
            clipboard.setPrimaryClip(ClipData.newPlainText("", ""))
        }
        return true
    }

    /** The WorkManager half of the clear (the process may be gone after a minute). Carries only the clip's time stamp. */
    class ClearWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
        override fun doWork(): Result {
            clearIfStillOurs(applicationContext, inputData.getLong(KEY_STAMP, -1L), code = null)
            return Result.success()
        }
    }
}
