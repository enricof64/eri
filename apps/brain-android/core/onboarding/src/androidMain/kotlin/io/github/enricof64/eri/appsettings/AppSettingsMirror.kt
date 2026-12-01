// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.appsettings

import android.content.Context
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields
import io.github.enricof64.eri.shared.appsettings.AppSettingsPlan
import io.github.enricof64.eri.shared.appsettings.AppSettingsValues
import io.github.enricof64.eri.shared.appsettings.DeviceSettingsReport
import io.github.enricof64.eri.shared.net.AppSettingsApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.ui.theme.ThemeSettings
import io.ktor.client.HttpClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * One store on the phone that mirrors some fields of `/v1/app/settings` (SPEC brain-assist
 * §182.5): the server has the person's choice, the store is the copy valid offline.
 */
interface AppSettingsBinding {
    /** [into] with this store's current values for its fields. */
    fun local(into: AppSettingsValues): AppSettingsValues
    /** The fields this phone has a value of its own for (pushed once if the server never stored them). */
    fun localSet(): Set<String>
    /** The server's values (null = not stored, leave the phone's): written without pushing back. */
    fun apply(v: AppSettingsValues)
}

/** The apps' theme ([ThemeSettings]): the same `theme` field in every app. */
class ThemeBinding(context: Context) : AppSettingsBinding {
    private val app = context.applicationContext
    override fun local(into: AppSettingsValues) = into.copy(theme = ThemeSettings.wire(app))
    override fun localSet() = if (ThemeSettings.isSet(app)) setOf(AppSettingsFields.THEME) else emptySet()
    override fun apply(v: AppSettingsValues) { v.theme?.let { ThemeSettings.applyServer(app, it) } }
}

/**
 * The settings sync of ERI Chat, Note and Task, the same rules as ERI Brain's
 * `AppSettingsSync` (§182.3): a change made here marks the field «dirty» and pushes it
 * (offline it waits for the next sync); a sync — app in the foreground at most every
 * [EVERY_MS], or after a change — does GET, pushes the dirty fields and, once, the local
 * values the server has never stored, then writes the server's values into the stores.
 * Only the active profile is synced: the stores are per phone, not per profile.
 * After each sync the app's device-bound settings ([report]: this app's push device id
 * and what only this phone decides) go to `PUT /v1/app/settings/devices/{id}`, as ERI
 * Brain's do (SPEC §188.4): the web lists them read-only, per phone and app.
 */
class AppSettingsMirror(
    context: Context,
    private val profiles: ProfileStore,
    private val http: HttpClient,
    private val scope: CoroutineScope,
    private val bindings: List<AppSettingsBinding>,
    private val report: (() -> Pair<String, DeviceSettingsReport>?)? = null,
) {
    private val prefs = context.applicationContext.getSharedPreferences("app_settings_sync", Context.MODE_PRIVATE)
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
        scope.launch { runCatching { sync() }.onFailure { Log.i(TAG, "app settings: sync skipped (${it.message})") } }
    }

    suspend fun sync() = lock.withLock {
        val p = profiles.state.value.active ?: return@withLock
        val token = profiles.token(p.id) ?: return@withLock
        val api = AppSettingsApi(p.serverUrl, token, http)
        var view = api.view()
        val pending = dirty()
        val localSet = bindings.flatMap { it.localSet() }.toSet()
        val push = AppSettingsPlan.push(view, pending, localSet)
        if (push.isNotEmpty()) {
            try {
                val local = bindings.fold(AppSettingsValues()) { acc, b -> b.local(acc) }
                view = api.put(AppSettingsPlan.patch(local, push))
                synchronized(this) { setDirty(dirty() - pending) }
            } catch (e: BrainApiException) {
                // refused (4xx): the server's value wins, a bad value must not retry forever
                if (e.status in 400..499) synchronized(this) { setDirty(dirty() - pending) }
                throw e
            }
        }
        val values = AppSettingsPlan.apply(view, except = dirty())
        bindings.forEach { runCatching { it.apply(values) } }
        prefs.edit { putLong(KEY_SYNCED, System.currentTimeMillis()) }
        report?.let { r ->
            runCatching { r()?.let { (id, body) -> api.report(id, body) } }
                .onFailure { Log.i(TAG, "app settings: device report skipped (${it.message})") }
        }
    }

    companion object {
        private const val TAG = "EriAppSettings"
        private const val KEY_DIRTY = "dirty"
        private const val KEY_SYNCED = "synced"
        private const val EVERY_MS = 10 * 60 * 1000L
    }
}
