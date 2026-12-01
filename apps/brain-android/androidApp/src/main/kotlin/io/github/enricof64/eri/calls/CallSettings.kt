// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Impostazioni di P7 «Chiamate» (SharedPreferences in chiaro: nessun segreto).
 * Tutto SPENTO di default: scheda e importatore si attivano da Profili, uno per
 * uno, con la spiegazione dei permessi (linee guida §5.7).
 */
class CallSettings private constructor(context: Context) {
    private val app: Context = context.applicationContext
    private val prefs: SharedPreferences = context.applicationContext.getSharedPreferences("brain_calls", Context.MODE_PRIVATE)
    private val _changes = MutableStateFlow(0L)
    /** Cresce a ogni modifica: la UI si ricompone. */
    val changes: StateFlow<Long> = _changes.asStateFlow()

    private fun bump() { _changes.value = _changes.value + 1 }

    var cardEnabled: Boolean
        get() = prefs.getBoolean("card", false)
        set(v) { prefs.edit { putBoolean("card", v) }; bump() }

    var importEnabled: Boolean
        get() = prefs.getBoolean("import", false)
        set(v) { prefs.edit { putBoolean("import", v) }; bump() }

    /**
     * Upload solo in Wi-Fi (deciso sulla rete fisica: vedi NetworkPolicy). Default sì: è audio.
     * Scelta della persona, sul server da SPEC §182 (`calls_wifi_only`): una modifica qui va là.
     * Scheda, import, cartella e nota legale restano del telefono (permessi, SAF).
     */
    var wifiOnly: Boolean
        get() = prefs.getBoolean("wifi_only", true)
        set(v) {
            prefs.edit { putBoolean("wifi_only", v) }; bump()
            app.container.appSettings.changed(AppSettingsFields.CALLS_WIFI_ONLY)
        }

    val wifiOnlySet: Boolean get() = prefs.contains("wifi_only")

    /** Il valore del server (SPEC §182), senza rimandarlo indietro. */
    fun applyServerWifiOnly(v: Boolean) {
        if (prefs.contains("wifi_only") && prefs.getBoolean("wifi_only", true) == v) return
        prefs.edit { putBoolean("wifi_only", v) }; bump()
    }

    /** Cartella delle registrazioni (albero SAF con permesso persistente). */
    var treeUri: String?
        get() = prefs.getString("tree_uri", null)
        set(v) { prefs.edit { putString("tree_uri", v) }; bump() }

    /** Nota legale (Francia, art. 226-1 c.p.) già mostrata e accettata. */
    var legalAck: Boolean
        get() = prefs.getBoolean("legal_ack", false)
        set(v) { prefs.edit { putBoolean("legal_ack", v) }; bump() }

    /**
     * Profilo usato per scheda e import, legato quando li si accende. null =
     * nessuno: vale solo se sul telefono c'è un profilo solo (CallsCore.profile).
     */
    var profileId: String?
        get() = prefs.getString("profile_id", null)
        set(v) { prefs.edit { putString("profile_id", v) }; bump() }

    var indexSyncedAt: Long
        get() = prefs.getLong("index_synced", 0L)
        set(v) { prefs.edit { putLong("index_synced", v) }; bump() }

    var indexSize: Int
        get() = prefs.getInt("index_size", 0)
        set(v) { prefs.edit { putInt("index_size", v) }; bump() }

    var indexError: String?
        get() = prefs.getString("index_error", null)
        set(v) { prefs.edit { putString("index_error", v) }; bump() }

    var lastScanAt: Long
        get() = prefs.getLong("last_scan", 0L)
        set(v) { prefs.edit { putLong("last_scan", v) }; bump() }

    /** Esito leggibile dell'ultima scansione («2 caricate», «in attesa del Wi-Fi»…). */
    var lastScanResult: String?
        get() = prefs.getString("last_scan_result", null)
        set(v) { prefs.edit { putString("last_scan_result", v) }; bump() }

    /** Istante della registrazione più recente vista nella cartella. */
    var newestRecordingMillis: Long
        get() = prefs.getLong("newest_recording", 0L)
        set(v) { prefs.edit { putLong("newest_recording", v) }; bump() }

    /** Avviso «registratore spento» (testo) e quando è stato notificato l'ultima volta. */
    var recorderWarning: String?
        get() = prefs.getString("recorder_warning", null)
        set(v) { prefs.edit { putString("recorder_warning", v) }; bump() }

    var recorderWarnedAt: Long
        get() = prefs.getLong("recorder_warned", 0L)
        set(v) { prefs.edit { putLong("recorder_warned", v) }; bump() }

    /** Registro dei file già caricati (idempotenza per nome), nelle stesse preferenze. */
    val ledgerStorage: KeyValueStorage = object : KeyValueStorage {
        override fun getString(key: String): String? = prefs.getString(key, null)
        override fun putString(key: String, value: String?) {
            prefs.edit { if (value == null) remove(key) else putString(key, value) }
        }
    }

    companion object {
        @Volatile private var instance: CallSettings? = null
        fun get(context: Context): CallSettings =
            instance ?: synchronized(this) { instance ?: CallSettings(context).also { instance = it } }
    }
}
