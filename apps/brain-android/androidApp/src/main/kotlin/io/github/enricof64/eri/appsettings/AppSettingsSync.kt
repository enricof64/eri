// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.appsettings

import android.content.Context
import android.os.Build
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.agenda.AgendaSettings
import io.github.enricof64.eri.assist.earcons.EarconStore
import io.github.enricof64.eri.assist.voice.offline.WakeWordService
import io.github.enricof64.eri.calls.CallSettings
import io.github.enricof64.eri.places.PlacesSettings
import io.github.enricof64.eri.push.PushManager
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields
import io.github.enricof64.eri.shared.appsettings.AppSettingsPlan
import io.github.enricof64.eri.shared.appsettings.AppSettingsValues
import io.github.enricof64.eri.shared.appsettings.DeviceSettingsReport
import io.github.enricof64.eri.shared.net.AppSettingsApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.theme.ThemeSettings
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonPrimitive

/**
 * The phone's side of SPEC brain-assist §182: the person's app settings live on the
 * server (`/v1/app/settings`, edited on the web first); the stores on the phone
 * (offline voice, earcons, calls, screen privacy, theme) are the local copy, valid offline.
 *
 * - A change made in the app marks the field «dirty» and pushes it; offline it stays
 *   dirty and goes at the next sync (the phone's last change wins over an older one).
 * - A sync (app in the foreground, at most every [EVERY_MS], or after a change):
 *   GET; push the dirty fields and, once, the local values the server has never
 *   stored (migration from SharedPreferences); then write the server's values into
 *   the stores (without pushing them back) and report this phone's device-bound
 *   settings, which the web lists read-only.
 * - Only the active profile is synced: the stores are per phone, not per profile.
 */
class AppSettingsSync(context: Context, private val c: AppContainer) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("app_settings_sync", Context.MODE_PRIVATE)
    private val lock = Mutex()

    private fun dirty(): Set<String> = prefs.getStringSet(KEY_DIRTY, emptySet()).orEmpty().toSet()
    private fun setDirty(v: Set<String>) = prefs.edit { putStringSet(KEY_DIRTY, v) }

    /** A store changed [field] because the person did it here. */
    fun changed(field: String) {
        synchronized(this) { setDirty(dirty() + field) }
        launchSync()
    }

    /** From the foreground: a sync if the last one is old or something waits to be pushed. */
    fun syncInBackground() {
        val last = prefs.getLong(KEY_SYNCED, 0L)
        if (dirty().isEmpty() && System.currentTimeMillis() - last < EVERY_MS) return
        launchSync()
    }

    private fun launchSync() {
        c.appScope.launch { runCatching { sync() }.onFailure { Log.i(TAG, "app settings: sync skipped (${it.message})") } }
    }

    suspend fun sync() = lock.withLock {
        val p = c.profiles.state.value.active ?: return@withLock
        val token = c.profiles.token(p.id) ?: return@withLock
        val api = AppSettingsApi(p.serverUrl, token, c.http)
        var view = api.view()
        val pending = dirty()
        val push = AppSettingsPlan.push(view, pending, localSet())
        if (push.isNotEmpty()) {
            try {
                view = api.put(AppSettingsPlan.patch(local(), push))
                synchronized(this) { setDirty(dirty() - pending) }
            } catch (e: BrainApiException) {
                // refused (4xx): the server's value wins, a bad value must not retry forever
                if (e.status in 400..499) synchronized(this) { setDirty(dirty() - pending) }
                throw e
            }
        }
        // a field changed here while this sync ran keeps the phone's value (it goes next time)
        apply(AppSettingsPlan.apply(view, except = dirty()))
        prefs.edit { putLong(KEY_SYNCED, System.currentTimeMillis()) }
        runCatching { api.report(PushManager.deviceId(app), report()) }
            .onFailure { Log.i(TAG, "app settings: device report skipped (${it.message})") }
    }

    private fun local() = AppSettingsValues(
        wakePhrase = c.offlineVoice.settings.value.wakePhrase,
        earconVolume = EarconStore.get(app).volume,
        earconMuteInDnd = EarconStore.get(app).muteInDnd,
        callsWifiOnly = CallSettings.get(app).wifiOnly,
        screenExcludedApps = c.excludedApps.patterns.value,
        // §182.5
        theme = ThemeSettings.wire(app),
        voiceOfflineMode = c.offlineVoice.wireMode(),
        voiceOfflineLang = c.offlineVoice.wireLang(),
        voiceOfflineWifiOnly = c.offlineVoice.settings.value.wifiOnly,
    )

    private fun localSet(): Set<String> = buildSet {
        if (c.offlineVoice.wakePhraseSet) add(AppSettingsFields.WAKE_PHRASE)
        addAll(EarconStore.get(app).localSet())
        if (CallSettings.get(app).wifiOnlySet) add(AppSettingsFields.CALLS_WIFI_ONLY)
        if (c.excludedApps.isSet) add(AppSettingsFields.SCREEN_EXCLUDED_APPS)
        if (ThemeSettings.isSet(app)) add(AppSettingsFields.THEME)
        addAll(c.offlineVoice.voicePrefsSet)
    }

    private fun apply(v: AppSettingsValues) {
        v.wakePhrase?.let { id ->
            val before = c.offlineVoice.settings.value.wakePhrase
            c.offlineVoice.applyServerWakePhrase(id)
            // the spotter follows by itself; a restart only refreshes the notification text
            if (before != c.offlineVoice.settings.value.wakePhrase && c.offlineVoice.settings.value.wakeWord) {
                runCatching { WakeWordService.start(app) }
            }
        }
        EarconStore.get(app).applyServer(v.earconVolume, v.earconMuteInDnd)
        v.callsWifiOnly?.let { CallSettings.get(app).applyServerWifiOnly(it) }
        v.screenExcludedApps?.let { c.excludedApps.applyServer(it) }
        v.theme?.let { ThemeSettings.applyServer(app, it) }
        c.offlineVoice.applyServerVoice(v.voiceOfflineMode, v.voiceOfflineLang, v.voiceOfflineWifiOnly)
    }

    /** What only this phone can decide (permissions, folders, per-phone switches). Never a path or a URI. */
    private fun report(): DeviceSettingsReport {
        val calls = CallSettings.get(app)
        return DeviceSettingsReport(
            label = "${Build.MANUFACTURER} ${Build.MODEL}".trim().take(60),
            app = "brain",
            local = mapOf(
                "wake_word_on" to JsonPrimitive(c.offlineVoice.settings.value.wakeWord),
                "calls_card" to JsonPrimitive(calls.cardEnabled),
                "calls_import" to JsonPrimitive(calls.importEnabled),
                "calls_folder_set" to JsonPrimitive(calls.treeUri != null),
                "agenda_phone_upload" to JsonPrimitive(AgendaSettings.get(app).phoneUpload),
                "places_enabled" to JsonPrimitive(PlacesSettings.get(app).enabled),
                "push_enabled" to JsonPrimitive(PushManager.state.value.enabled),
            ),
        )
    }

    companion object {
        private const val TAG = "BrainAppSettings"
        private const val KEY_DIRTY = "dirty"
        private const val KEY_SYNCED = "synced"
        private const val EVERY_MS = 10 * 60 * 1000L
    }
}
