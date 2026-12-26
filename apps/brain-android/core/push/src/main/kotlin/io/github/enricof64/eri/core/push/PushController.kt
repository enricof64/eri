// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.push

import android.app.Activity
import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.ktor.client.HttpClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.UnifiedPush

/** [PushStore] on an app's SharedPreferences (the file each app always used). */
class SharedPrefsPushStore(private val prefs: SharedPreferences) : PushStore {
    override fun getString(key: String): String? = prefs.getString(key, null)
    override fun getLong(key: String): Long = prefs.getLong(key, 0L)
    override fun getBoolean(key: String): Boolean = prefs.getBoolean(key, false)
    override fun putString(key: String, value: String) = prefs.edit { putString(key, value) }
    override fun putLong(key: String, value: Long) = prefs.edit { putLong(key, value) }
    override fun putBoolean(key: String, value: Boolean) = prefs.edit { putBoolean(key, value) }
    override fun remove(key: String) = prefs.edit { remove(key) }
}

/** [PushDistributor] on the UnifiedPush connector. */
class UnifiedPushDistributor(private val context: Context) : PushDistributor {
    override fun register(instance: String, messageForDistributor: String) =
        UnifiedPush.register(context, instance = instance, messageForDistributor = messageForDistributor)
    override fun unregister(instance: String) = UnifiedPush.unregister(context, instance)
    override fun ackDistributor(): String? = UnifiedPush.getAckDistributor(context)
    override fun hasDistributor(): Boolean =
        UnifiedPush.getAckDistributor(context) != null || UnifiedPush.getSavedDistributor(context) != null
    override fun anyInstalled(): Boolean = UnifiedPush.getDistributors(context).isNotEmpty()
}

/** What an app hands [PushController] to build its [PushRegistrar]. */
class PushConfig(
    /** `PushApp.*`. */
    val app: String,
    /** e.g. "ERI Chat" (shown by the distributor). */
    val label: String,
    /** The SharedPreferences file (kept per app: installed apps keep their registrations). */
    val prefsName: String,
    val logTag: String,
    val profiles: ProfileStore,
    val http: HttpClient,
    val scope: CoroutineScope,
    val deviceId: () -> String,
    val serverErrorPrefix: String = "",
    val missingTokenError: String? = null,
)

/**
 * An app's push entry point (each app has an `object … : PushController`):
 * the [state] for its UI and the calls the UI, the app start and the
 * [AppPushService] make. The registrar is built on first use from the
 * app's container ([config]).
 */
open class PushController(private val config: (Context) -> PushConfig) {
    private val _state = MutableStateFlow(PushState())
    val state: StateFlow<PushState> = _state.asStateFlow()

    @Volatile private var registrar: PushRegistrar? = null

    protected fun prefs(ctx: Context): SharedPreferences =
        ctx.applicationContext.getSharedPreferences(cfg(ctx).prefsName, Context.MODE_PRIVATE)

    @Volatile private var cachedConfig: PushConfig? = null
    private fun cfg(ctx: Context): PushConfig =
        cachedConfig ?: synchronized(this) { cachedConfig ?: config(ctx.applicationContext).also { cachedConfig = it } }

    fun registrar(ctx: Context): PushRegistrar = registrar ?: synchronized(this) {
        registrar ?: run {
            val app = ctx.applicationContext
            val c = cfg(app)
            PushRegistrar(
                app = c.app, label = c.label, profiles = c.profiles, http = c.http, scope = c.scope,
                deviceId = c.deviceId,
                store = SharedPrefsPushStore(app.getSharedPreferences(c.prefsName, Context.MODE_PRIVATE)),
                distributor = UnifiedPushDistributor(app),
                log = PushLog { level, msg -> if (level == 'w') Log.w(c.logTag, msg) else Log.i(c.logTag, msg) },
                serverErrorPrefix = c.serverErrorPrefix,
                missingTokenError = c.missingTokenError,
                publish = { _state.value = it },
            ).also { registrar = it }
        }
    }

    /** Re-reads the state (at start and after every change). */
    fun refresh(ctx: Context) { registrar(ctx).refresh() }

    /**
     * Explicit activation from the UI: picks the distributor (the default
     * one, or asks Android if there are several) and registers every
     * profile. `onResult(false)` = no distributor.
     */
    fun enable(activity: Activity, onResult: (Boolean) -> Unit) {
        val ctx = activity.applicationContext
        UnifiedPush.tryUseCurrentOrDefaultDistributor(activity) { ok ->
            val r = registrar(ctx)
            if (ok) {
                r.setEnabled(true)
                r.registerAll()
            }
            r.refresh()
            onResult(ok)
        }
    }

    /** Notifications off: every profile is unregistered on its server, then locally. */
    open fun disable(ctx: Context) {
        val r = registrar(ctx)
        r.setEnabled(false)
        cfg(ctx).profiles.state.value.profiles.forEach { pr -> cfg(ctx).scope.launch { r.forgetProfile(pr) } }
        r.refresh()
    }

    /** At start and when the profile list changes (see [PushRegistrar.registerAll]). */
    fun registerAll(ctx: Context) = registrar(ctx).registerAll()

    suspend fun syncAll(ctx: Context, checkServer: Boolean = false) = registrar(ctx).syncAll(checkServer)

    suspend fun onNewEndpoint(ctx: Context, instance: String, url: String, p256dh: String?, auth: String?) =
        registrar(ctx).onNewEndpoint(instance, url, p256dh, auth)

    fun onFailed(ctx: Context, instance: String, reason: String) = registrar(ctx).onFailed(instance, reason)

    fun onUnregistered(ctx: Context, instance: String) = registrar(ctx).onUnregistered(instance)

    /** Profile removed / logged out: server first (with its token), then the instance. */
    suspend fun forgetProfile(ctx: Context, profile: Profile) = registrar(ctx).forgetProfile(profile)

    suspend fun ackReceived(ctx: Context, instance: String, ids: List<String>) = registrar(ctx).ackReceived(instance, ids)

    fun hasKeys(ctx: Context, instance: String): Boolean = registrar(ctx).hasKeys(instance)

    fun profileName(ctx: Context, instance: String): String? = registrar(ctx).profileName(instance)

    /** The app's scope (network work that outlives a service or receiver). */
    fun scope(ctx: Context): CoroutineScope = cfg(ctx).scope
}
