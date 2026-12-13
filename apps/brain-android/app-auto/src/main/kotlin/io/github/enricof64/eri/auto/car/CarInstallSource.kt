// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.auto.car

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.assist.car.CAR_TAG

/**
 * SPEC §183: why ERI Auto shows up (or not) in Android Auto's launcher.
 *
 * Android Auto lists Car App Library apps ([ChatCarAppService]) only when a
 * trusted source installed them, i.e. Google Play. Android Auto's developer
 * option «Unknown sources» does NOT cover them: only media, messaging
 * notifications and parked apps
 * (https://developer.android.com/training/cars/testing#unknown-sources).
 * Android Auto looks at who INITIATED the install: `pm install -i
 * com.android.vending` is not enough, an installer must open the session on
 * Google Play's behalf (Obtainium with Shizuku and «Imposta Google Play come
 * fonte di installazione», or KingInstaller with Shizuku).
 */
object CarInstallSource {
    const val PLAY_STORE = "com.android.vending"

    enum class Status { PLAY, NOT_PLAY, UNKNOWN }

    /**
     * [initiating] = who started the install, [installing] = the registered
     * installer. Android Auto goes by the first; the second is a fallback for
     * when the system does not say.
     */
    fun classify(initiating: String?, installing: String?): Status {
        val who = initiating?.takeIf { it.isNotBlank() } ?: installing?.takeIf { it.isNotBlank() }
        return when (who) {
            null -> Status.UNKNOWN
            PLAY_STORE -> Status.PLAY
            else -> Status.NOT_PLAY
        }
    }

    data class Info(val status: Status, val initiating: String?, val installing: String?) {
        /** The package shown to the person as «installed by». */
        val origin: String? get() = initiating?.takeIf { it.isNotBlank() } ?: installing?.takeIf { it.isNotBlank() }
    }

    fun read(context: Context): Info = try {
        val s = context.packageManager.getInstallSourceInfo(context.packageName)
        Info(classify(s.initiatingPackageName, s.installingPackageName), s.initiatingPackageName, s.installingPackageName)
    } catch (e: Exception) {
        Log.w(CAR_TAG, "install source not readable", e)
        Info(Status.UNKNOWN, null, null)
    }
}
