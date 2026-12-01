// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import android.content.Context
import android.telephony.TelephonyManager
import androidx.core.content.edit
import io.github.enricof64.eri.messaggi.domain.sms.SmsAddress
import java.util.Locale

/** The switch «Read SMS from this phone» — a plain boolean, no SMS content. */
class PrefsLocalSmsSettings(context: Context) : LocalSmsSettings {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_local_sms", Context.MODE_PRIVATE)

    override var enabled: Boolean
        get() = prefs.getBoolean(KEY_ENABLED, false)
        set(value) { prefs.edit { putBoolean(KEY_ENABLED, value) } }

    /** Opt-in notifications for SMS that only this phone has (OFF by default). Google Messages already
     * notifies for every SMS, so this is for the days the app is the only thing looking. */
    var notifyEnabled: Boolean
        get() = prefs.getBoolean(KEY_NOTIFY, false)
        set(value) {
            prefs.edit {
                putBoolean(KEY_NOTIFY, value)
                // Turning it on never notifies for what is already in the provider.
                if (value) putLong(KEY_NOTIFIED_UP_TO, System.currentTimeMillis())
            }
        }

    /** Messages up to this instant were already considered by the local notifier. */
    var notifiedUpToMillis: Long
        get() = prefs.getLong(KEY_NOTIFIED_UP_TO, 0L)
        set(value) { prefs.edit { putLong(KEY_NOTIFIED_UP_TO, value) } }

    private companion object {
        const val KEY_ENABLED = "enabled"
        const val KEY_NOTIFY = "notify"
        const val KEY_NOTIFIED_UP_TO = "notified_up_to"
    }
}

/** The device's own region (SIM country, else network, else locale) as a calling code. */
object DeviceRegion {
    fun callingCode(context: Context): String {
        val tm = runCatching { context.getSystemService(TelephonyManager::class.java) }.getOrNull()
        val iso = tm?.simCountryIso?.takeIf { it.isNotBlank() }
            ?: tm?.networkCountryIso?.takeIf { it.isNotBlank() }
            ?: Locale.getDefault().country
        return SmsAddress.regionCallingCode(iso)
    }
}
