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

    private companion object { const val KEY_ENABLED = "enabled" }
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
