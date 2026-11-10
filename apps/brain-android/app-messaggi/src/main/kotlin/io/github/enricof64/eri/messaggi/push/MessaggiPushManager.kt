package io.github.enricof64.eri.messaggi.push

import android.content.Context
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.messaggi.BuildConfig
import io.github.enricof64.eri.messaggi.messaggiContainer
import org.unifiedpush.android.connector.UnifiedPush

/**
 * ERI Messaggi's own UnifiedPush registration. Unlike the brain-assist family's
 * `:core:push` (`PushRegistrar`/`PushController`), there is no server of ours in the loop here:
 * the pusher is registered directly on the Matrix homeserver (`POST pushers/set`), and Synapse
 * pushes straight to ntfy's own Matrix push-gateway endpoint — see [PushGatewayPayload]'s doc.
 * Only the UnifiedPush *connector* plumbing is shared with the rest of the family: the
 * distributor another ERI app already picked on this phone is reused as-is (SPEC §4.A: the
 * distributor choice is per-device, not per-app) — `:core:push`'s `UnifiedPushDistributor` isn't
 * pulled in just for that, since `UnifiedPush.register`/`.unregister` are already this thin.
 *
 * One Matrix session at a time (unlike Second Brain's several profiles — see `MatrixSession`),
 * so a single fixed [INSTANCE] is enough; there is no per-profile bookkeeping to do.
 */
object MessaggiPushManager {
    private const val TAG = "MessaggiPush"
    private const val PREFS = "messaggi_push"
    private const val KEY_SYNCED_PUSHKEY = "synced_pushkey"
    private const val KEY_SYNCED_USER = "synced_user_id"

    /** Fixed: one Matrix account signed in at a time (see the class doc). */
    const val INSTANCE = "messaggi"
    const val APP_ID = "io.github.enricof64.eri.messaggi"

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** `BuildConfig.PUSH_GATEWAY_URL` (`brain.messaggi.pushGatewayUrl`/`BRAIN_MESSAGGI_PUSH_GATEWAY_URL`,
     * e.g. an ntfy instance's `/_matrix/push/v1/notify`) — no personal value baked into this
     * source (see this repo's own rule on that). Empty on a fork that sets no gateway: push
     * simply never registers. */
    private fun gatewayUrl(): String? = BuildConfig.PUSH_GATEWAY_URL.takeIf { it.isNotBlank() }

    /**
     * Called at app start (already signed in from a previous run) and right after a successful
     * sign-in. A no-op without a Matrix session, without a push gateway configured for this
     * build, or without a UnifiedPush distributor already saved on this phone — this app never
     * shows its own distributor picker; it only activates once another ERI app has (SPEC §4.A:
     * one choice per device).
     */
    fun registerAll(context: Context) {
        val app = context.applicationContext
        if (app.messaggiContainer.session.current() == null) return
        if (gatewayUrl() == null) return
        if (UnifiedPush.getAckDistributor(app) == null && UnifiedPush.getSavedDistributor(app) == null) {
            Log.i(TAG, "no UnifiedPush distributor on this phone yet: push stays off until another ERI app enables one")
            return
        }
        runCatching { UnifiedPush.register(app, instance = INSTANCE, messageForDistributor = "ERI Messaggi") }
            .onFailure { Log.w(TAG, "register: ${it.message}") }
    }

    /**
     * The distributor gave (or renewed) an endpoint: (re-)register it as a Matrix pusher. The
     * previous pushkey, if different (a token refresh, or a different account signed in since),
     * is dropped first — otherwise the homeserver would keep two live pushers, one of them dead,
     * until it eventually gives up on it on its own.
     */
    suspend fun onNewEndpoint(context: Context, url: String) {
        val app = context.applicationContext
        val container = app.messaggiContainer
        val account = container.session.current() ?: return
        val token = container.session.accessToken() ?: return
        val gateway = gatewayUrl() ?: return
        val store = prefs(app)
        val oldPushkey = store.getString(KEY_SYNCED_PUSHKEY, null)
        val oldUser = store.getString(KEY_SYNCED_USER, null)
        if (oldPushkey != null && (oldPushkey != url || oldUser != account.userId)) {
            runCatching { container.api.removePusher(account.homeserverUrl, token, oldPushkey, APP_ID) }
                .onFailure { Log.w(TAG, "remove stale pusher: ${it.message}") }
        }
        runCatching {
            container.api.setPusher(
                homeserverUrl = account.homeserverUrl,
                token = token,
                pushkey = url,
                gatewayUrl = gateway,
                appId = APP_ID,
                appDisplayName = "ERI Messaggi",
                deviceDisplayName = account.deviceId,
            )
        }.onSuccess {
            store.edit { putString(KEY_SYNCED_PUSHKEY, url); putString(KEY_SYNCED_USER, account.userId) }
            Log.i(TAG, "Matrix pusher registered")
        }.onFailure { Log.w(TAG, "set pusher: ${it.message}") }
    }

    fun onFailed(context: Context, reason: String) {
        Log.w(TAG, "UnifiedPush registration failed: $reason")
    }

    fun onUnregistered(context: Context) {
        prefs(context).edit { clear() }
    }

    /**
     * Sign-out: tells the homeserver first — it still has a valid token at this point — then
     * drops the local UnifiedPush instance, same ordering as the brain-assist family's
     * `PushRegistrar.forgetProfile` and for the same reason (the token is gone right after this
     * call returns, from the caller's own `MatrixSyncEngine.logout()`).
     */
    suspend fun forget(context: Context) {
        val app = context.applicationContext
        val container = app.messaggiContainer
        val account = container.session.current()
        val token = container.session.accessToken()
        val pushkey = prefs(app).getString(KEY_SYNCED_PUSHKEY, null)
        if (account != null && token != null && pushkey != null) {
            runCatching { container.api.removePusher(account.homeserverUrl, token, pushkey, APP_ID) }
                .onFailure { Log.w(TAG, "remove pusher at sign-out: ${it.message}") }
        }
        runCatching { UnifiedPush.unregister(app, INSTANCE) }
        prefs(app).edit { clear() }
    }
}
