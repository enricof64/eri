package io.github.enricof64.eri.messaggi.push

import android.content.Context
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.messaggi.messaggiContainer
import org.unifiedpush.android.connector.UnifiedPush

/**
 * ERI Messaggi's own UnifiedPush registration. Unlike the brain-assist family's
 * `:core:push` (`PushRegistrar`/`PushController`), there is no server of ours in the loop here:
 * the pusher is registered directly on the Matrix homeserver (`POST pushers/set`), and Synapse
 * pushes straight to the gateway the distributor's own endpoint lives on — see
 * [NtfyMatrixGateway] for how that URL is derived and [PushGatewayPayload]'s doc for the payload
 * shape. Only the UnifiedPush *connector* calls are shared with the rest of the family;
 * `:core:push`'s `PushRegistrar`/`AppPushService` are NOT, since those target a brain-assist-style
 * server and a `{title, body}` message shape Synapse's push gateway payload never has.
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

    /**
     * Called at app start (already signed in from a previous run) and right after a successful
     * sign-in. A no-op without a Matrix session. The UnifiedPush connector's own
     * `getSavedDistributor`/`getAckDistributor` are backed by a database private to THIS app
     * (verified against the connector's own sources — `SQLiteOpenHelper` on the app's own data
     * dir), never shared with another ERI app that already picked a distributor, so this cannot
     * just check for one and otherwise do nothing: it always calls
     * `tryUseCurrentOrDefaultDistributor`, which reuses this app's own saved choice if it has
     * one, or silently picks the one distributor installed with no dialog if there is exactly
     * one (ntfy, in practice — the only case this phone has). With zero or more than one
     * installed it asks nothing (no Activity here to ask with) and push simply stays off; an
     * explicit opt-in UI, if ever added, would be the only thing that needs an Activity.
     *
     * The `Context` overload is deprecated in the connector in favour of the `Activity` one
     * (which CAN show a picker when there is more than one distributor) — accepted here on
     * purpose: there is no Activity at any of this function's call sites (app start, right after
     * sign-in), and the auto-pick behaviour this needs still works through it.
     */
    fun registerAll(context: Context) {
        val app = context.applicationContext
        if (app.messaggiContainer.session.current() == null) return
        @Suppress("DEPRECATION")
        UnifiedPush.tryUseCurrentOrDefaultDistributor(app) { ok ->
            if (ok) {
                runCatching { UnifiedPush.register(app, instance = INSTANCE, messageForDistributor = "ERI Messaggi") }
                    .onFailure { Log.w(TAG, "register: ${it.message}") }
            } else {
                Log.i(TAG, "no UnifiedPush distributor could be auto-selected (none installed, or more than one with no Activity to ask): push stays off")
            }
        }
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
        val gateway = NtfyMatrixGateway.from(url) ?: run {
            Log.w(TAG, "endpoint is not an ntfy-shaped http(s) URL: no pusher registered")
            return
        }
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
