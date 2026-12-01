// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import android.content.Context
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.messaggi.messaggiContainer
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.UnifiedPush
import org.unifiedpush.android.connector.data.ResolvedDistributor
import java.security.MessageDigest

/**
 * ERI Message's own UnifiedPush registration. Unlike the brain-assist family's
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
    /** The endpoint the distributor last handed this instance — kept even when [syncPusher]
     * below hasn't managed to register it yet (no session, a failed call), so [registerAll] can
     * retry registering it on the CURRENT token without waiting for another `onNewEndpoint`
     * callback, which only fires when the endpoint itself changes. */
    private const val KEY_LAST_ENDPOINT = "last_endpoint"
    /** The endpoint and token fingerprint the homeserver was last told about successfully. */
    private const val KEY_SYNCED_PUSHKEY = "synced_pushkey"
    private const val KEY_SYNCED_FP = "synced_token_fp"

    /** Fixed: one Matrix account signed in at a time (see the class doc). */
    const val INSTANCE = "messaggi"
    const val APP_ID = "io.github.enricof64.eri.messaggi"

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** Short SHA-256 of the token: tells "same token" apart from a refreshed one without
     * storing it (same trick `:core:push`'s `PushRegistrar.fingerprint` uses). */
    private fun fingerprint(token: String): String =
        MessageDigest.getInstance("SHA-256").digest(token.toByteArray())
            .take(12).joinToString("") { "%02x".format(it) }

    /**
     * Called at app start (already signed in from a previous run) and right after a successful
     * sign-in. A no-op without a Matrix session.
     *
     * Deliberately NOT `UnifiedPush.tryUseCurrentOrDefaultDistributor`: read against the
     * connector's own sources (3.3.5), its `Context` overload falls through to
     * `tryUseDefaultDistributor`, whose `ResolvedDistributor.ToSelect` branch (more than one
     * distributor installed, none chosen yet) calls `context.startActivity(...)` on WHATEVER
     * context it was given, with no `FLAG_ACTIVITY_NEW_TASK` — called with an application
     * context (true at both of this function's call sites: app start, right after sign-in, see
     * below) that throws, crashing the app at startup rather than just leaving push off. Calling
     * [UnifiedPush.resolveDefaultDistributor] directly first avoids ever reaching that branch
     * from here: its `Found` case only calls `saveDistributor` + `register` (no Activity
     * involved), and `ToSelect`/`NoneAvailable` are logged and left for push to simply stay off
     * — only an explicit opt-in UI, if ever added, would run from an Activity and could offer a
     * picker for the ambiguous `ToSelect` case.
     *
     * On success this also re-syncs the pusher against whatever endpoint is already known
     * ([KEY_LAST_ENDPOINT]) using the CURRENT token: the connector only triggers a new
     * `onNewEndpoint` callback when the endpoint itself changes, so a re-login (new token, same
     * device/distributor/endpoint) would otherwise never re-register — Synapse drops a pusher
     * when its access token is invalidated (`AuthHandler.delete_access_token`, verified in the
     * homeserver's own source), so the one tied to the OLD token is already gone by the time
     * this runs; without this re-sync nothing would ever replace it.
     */
    fun registerAll(context: Context) {
        val app = context.applicationContext
        val container = app.messaggiContainer
        if (container.session.current() == null) return
        when (val resolved = UnifiedPush.resolveDefaultDistributor(app)) {
            is ResolvedDistributor.Found -> {
                UnifiedPush.saveDistributor(app, resolved.packageName)
                runCatching { UnifiedPush.register(app, instance = INSTANCE, messageForDistributor = "ERI Message") }
                    .onFailure { Log.w(TAG, "register: ${it.message}") }
                prefs(app).getString(KEY_LAST_ENDPOINT, null)?.let { endpoint ->
                    container.scope.launch { syncPusher(app, endpoint) }
                }
            }
            ResolvedDistributor.ToSelect -> Log.i(TAG, "more than one UnifiedPush distributor installed, none chosen yet: needs a user pick (an Activity) this call site doesn't have — push stays off")
            ResolvedDistributor.NoneAvailable -> Log.i(TAG, "no UnifiedPush distributor installed: push stays off")
        }
    }

    /** The distributor gave (or renewed) an endpoint. */
    suspend fun onNewEndpoint(context: Context, url: String) {
        prefs(context).edit { putString(KEY_LAST_ENDPOINT, url) }
        syncPusher(context, url)
    }

    /**
     * Registers [endpoint] as a Matrix pusher for the CURRENT session, unless it is already the
     * one registered with the current token's fingerprint (a no-op re-sync from [registerAll]
     * at every app start would otherwise hit the homeserver every time for nothing). The
     * previous pushkey, if different, is dropped first — otherwise the homeserver would keep two
     * live pushers, one of them dead, until it eventually gives up on it on its own.
     */
    private suspend fun syncPusher(context: Context, endpoint: String) {
        val app = context.applicationContext
        val container = app.messaggiContainer
        val account = container.session.current() ?: return
        val token = container.session.accessToken() ?: return
        val gateway = NtfyMatrixGateway.from(endpoint) ?: run {
            Log.w(TAG, "endpoint is not an http(s) URL a Matrix gateway could live on: no pusher registered")
            return
        }
        val store = prefs(app)
        val fp = fingerprint(token)
        val oldPushkey = store.getString(KEY_SYNCED_PUSHKEY, null)
        if (oldPushkey == endpoint && store.getString(KEY_SYNCED_FP, null) == fp) return // already in sync
        if (oldPushkey != null && oldPushkey != endpoint) {
            runCatching { container.api.removePusher(account.homeserverUrl, token, oldPushkey, APP_ID) }
                .onFailure { Log.w(TAG, "remove stale pusher: ${it.message}") }
        }
        runCatching {
            container.api.setPusher(
                homeserverUrl = account.homeserverUrl,
                token = token,
                pushkey = endpoint,
                gatewayUrl = gateway,
                appId = APP_ID,
                appDisplayName = "ERI Message",
                deviceDisplayName = account.deviceId,
            )
        }.onSuccess {
            store.edit { putString(KEY_SYNCED_PUSHKEY, endpoint); putString(KEY_SYNCED_FP, fp) }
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
     * call returns, from the caller's own `MatrixSyncEngine.logout()` — which also drops any
     * pusher tied to it homeserver-side, per the same Synapse behaviour [registerAll] documents;
     * this explicit removal just beats that to it).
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
