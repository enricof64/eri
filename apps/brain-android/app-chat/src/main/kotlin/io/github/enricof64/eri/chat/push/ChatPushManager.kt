package io.github.enricof64.eri.chat.push

import android.app.Activity
import android.content.Context
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.push.PushApp
import io.github.enricof64.eri.shared.push.PushRegistration
import io.github.enricof64.eri.shared.push.PushSyncPolicy
import io.github.enricof64.eri.shared.push.PushSyncReason
import io.github.enricof64.eri.shared.push.PushSyncRecord
import io.github.enricof64.eri.shared.push.PushUnregistration
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.unifiedpush.android.connector.UnifiedPush
import java.security.MessageDigest

/** ERI Chat's push state, for the settings row. */
data class ChatPushState(
    val enabled: Boolean = false,
    val distributorInstalled: Boolean = false,
    /** Every profile is registered on its server with the current token. */
    val registered: Boolean = false,
    val error: String? = null,
)

/**
 * ERI Chat's own UnifiedPush registration (SPEC §4.A.3): one instance per
 * profile (`instance = profile.id`), registered on the server with
 * `app = "chat"` and the profile's token, so chat answers, ERI Code and
 * chat-originated approvals arrive HERE instead of in Second Brain.
 * Same re-registration rules as Second Brain ([PushSyncPolicy]).
 */
object ChatPushManager {
    private const val TAG = "ChatPush"
    private const val PREFS = "chat_push"

    private val _state = MutableStateFlow(ChatPushState())
    val state: StateFlow<ChatPushState> = _state.asStateFlow()
    private val syncLock = Mutex()

    private fun prefs(ctx: Context) = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun refresh(ctx: Context) {
        val p = prefs(ctx)
        val profiles = ctx.chatContainer.profiles.state.value.profiles
        _state.value = ChatPushState(
            enabled = p.getBoolean("enabled", false),
            distributorInstalled = runCatching { UnifiedPush.getDistributors(ctx).isNotEmpty() }.getOrDefault(false),
            registered = profiles.isNotEmpty() && profiles.all { p.getString("sync.fp.${it.id}", null) != null },
            error = profiles.firstNotNullOfOrNull { p.getString("error.${it.id}", null) },
        )
    }

    /** The settings toggle: picks the distributor (asks if several), registers every profile. */
    fun enable(activity: Activity, onResult: (Boolean) -> Unit) {
        val ctx = activity.applicationContext
        UnifiedPush.tryUseCurrentOrDefaultDistributor(activity) { ok ->
            if (ok) {
                prefs(ctx).edit { putBoolean("enabled", true) }
                registerAll(ctx)
            }
            refresh(ctx)
            onResult(ok)
        }
    }

    fun disable(ctx: Context) {
        prefs(ctx).edit { putBoolean("enabled", false) }
        val app = ctx.chatContainer
        app.profiles.state.value.profiles.forEach { pr ->
            app.appScope.launch { forgetProfile(ctx, pr) }
        }
        refresh(ctx)
    }

    /** At start and when profiles change: (re-)register with the distributor, then sync with the server. */
    fun registerAll(ctx: Context) {
        val p = prefs(ctx)
        if (!p.getBoolean("enabled", false)) { refresh(ctx); return }
        if (UnifiedPush.getAckDistributor(ctx) == null && UnifiedPush.getSavedDistributor(ctx) == null) {
            refresh(ctx); return
        }
        ctx.chatContainer.profiles.state.value.profiles.forEach { pr ->
            runCatching { UnifiedPush.register(ctx, instance = pr.id, messageForDistributor = "ERI Chat · ${pr.name}") }
                .onFailure { Log.w(TAG, "register ${pr.id}: ${it.message}") }
        }
        refresh(ctx)
        ctx.chatContainer.appScope.launch { syncAll(ctx, checkServer = true) }
    }

    suspend fun syncAll(ctx: Context, checkServer: Boolean = false) = syncLock.withLock {
        if (!prefs(ctx).getBoolean("enabled", false)) return@withLock
        ctx.chatContainer.profiles.state.value.profiles.forEach { pr ->
            runCatching { syncProfile(ctx, pr, checkServer, null) }
                .onFailure { Log.w(TAG, "push sync ${pr.name}: ${it.message}") }
        }
        refresh(ctx)
    }

    private suspend fun syncProfile(ctx: Context, profile: Profile, checkServer: Boolean, forced: PushSyncReason?) {
        val p = prefs(ctx)
        val app = ctx.chatContainer
        val instance = profile.id
        val endpoint = p.getString("endpoint.$instance", null) ?: return
        val token = app.profiles.token(instance) ?: return
        val api = BrainApi(profile.serverUrl, token, app.http)
        val fp = fingerprint(token)
        val last = p.getString("sync.fp.$instance", null)?.let { f ->
            PushSyncRecord(p.getString("sync.endpoint.$instance", "") ?: "", f, p.getLong("sync.at.$instance", 0L))
        }
        var healthy: Boolean? = null
        if (forced == null && checkServer && last != null && last.tokenFingerprint == fp) {
            healthy = runCatching { api.pushStatus(app.deviceId, PushApp.CHAT) }.getOrNull()?.healthy
        }
        val reason = forced ?: PushSyncPolicy.reason(last, endpoint, fp, System.currentTimeMillis(), healthy) ?: return
        val p256dh = p.getString("p256dh.$instance", null)
        val auth = p.getString("auth.$instance", null)
        val now = System.currentTimeMillis()
        when (PushSyncPolicy.keysAction(p256dh != null && auth != null,
            fromDistributor = reason == PushSyncReason.ENDPOINT_CHANGED,
            lastRekeyMs = p.getLong("rekey.at.$instance", 0L).takeIf { it > 0 }, nowMs = now)) {
            PushSyncPolicy.KeysAction.SEND_KEYS, PushSyncPolicy.KeysAction.REGISTER_PLAIN -> Unit
            PushSyncPolicy.KeysAction.WAIT -> return
            PushSyncPolicy.KeysAction.FRESH_ENDPOINT -> {
                // never register without keys: ask the distributor for a fresh endpoint + keys
                p.edit { putLong("rekey.at.$instance", now) }
                runCatching {
                    UnifiedPush.unregister(ctx, instance)
                    UnifiedPush.register(ctx, instance = instance, messageForDistributor = "ERI Chat · ${profile.name}")
                }
                return
            }
        }
        Log.i(TAG, "push re-register ${profile.name}: ${reason.log}")
        val err = try {
            api.registerPush(PushRegistration(endpoint, app.deviceId, profile.name, instance, p256dh, auth, app = PushApp.CHAT))
            null
        } catch (e: Exception) {
            e.message ?: e::class.simpleName
        }
        p.edit {
            if (err == null) {
                putString("sync.fp.$instance", fp); putString("sync.endpoint.$instance", endpoint)
                putLong("sync.at.$instance", System.currentTimeMillis()); remove("error.$instance")
            } else putString("error.$instance", err)
        }
    }

    private fun fingerprint(token: String): String =
        MessageDigest.getInstance("SHA-256").digest(token.toByteArray()).take(12).joinToString("") { "%02x".format(it) }

    suspend fun onNewEndpoint(ctx: Context, instance: String, url: String, p256dh: String?, auth: String?) {
        val app = ctx.chatContainer
        val profile = app.profiles.state.value.profiles.firstOrNull { it.id == instance }
        if (profile == null) {
            runCatching { UnifiedPush.unregister(ctx, instance) }
            return
        }
        prefs(ctx).edit {
            putString("endpoint.$instance", url)
            if (p256dh != null && auth != null) { putString("p256dh.$instance", p256dh); putString("auth.$instance", auth) }
            else { remove("p256dh.$instance"); remove("auth.$instance") }
        }
        syncLock.withLock { syncProfile(ctx, profile, checkServer = false, forced = PushSyncReason.ENDPOINT_CHANGED) }
        refresh(ctx)
    }

    fun onFailed(ctx: Context, instance: String, reason: String) {
        prefs(ctx).edit { putString("error.$instance", reason); remove("endpoint.$instance") }
        refresh(ctx)
    }

    fun onUnregistered(ctx: Context, instance: String) {
        prefs(ctx).edit { remove("endpoint.$instance"); remove("sync.fp.$instance") }
        refresh(ctx)
    }

    /** Profile removed / logged out (or notifications off): tell the server WITH the profile's token, then close the instance. */
    suspend fun forgetProfile(ctx: Context, profile: Profile) {
        val app = ctx.chatContainer
        runCatching {
            val token = app.profiles.token(profile.id) ?: return@runCatching
            BrainApi(profile.serverUrl, token, app.http)
                .unregisterPush(PushUnregistration(app.deviceId, profile.id, app = PushApp.CHAT))
        }.onFailure { Log.i(TAG, "server unregistration failed: ${it.message}") }
        runCatching { UnifiedPush.unregister(ctx, profile.id) }
        prefs(ctx).edit {
            listOf("endpoint", "error", "p256dh", "auth", "sync.fp", "sync.endpoint", "sync.at", "rekey.at")
                .forEach { remove("$it.${profile.id}") }
        }
        refresh(ctx)
    }

    fun profileName(ctx: Context, instance: String): String? =
        ctx.chatContainer.profiles.state.value.profiles.firstOrNull { it.id == instance }?.name

    /** Whether this profile has been prompted to enable push (2026-10-25). */
    fun isPrompted(ctx: Context, profileId: String): Boolean =
        prefs(ctx).getBoolean("push_prompted.$profileId", false)

    /** Mark this profile as prompted (shown the first-time push enable dialog). */
    fun markPrompted(ctx: Context, profileId: String) {
        prefs(ctx).edit { putBoolean("push_prompted.$profileId", true) }
    }
}
