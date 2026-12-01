// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.push

import android.content.Context
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.container
import io.github.enricof64.eri.core.push.PushConfig
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushApp
import io.github.enricof64.eri.shared.push.PushSyncPolicy
import java.util.UUID

private const val TAG = "BrainPush"
private const val PREFS = "brain_push"

/**
 * Second Brain's push registration (SPEC §4.A): the shared logic is in
 * :core:push ([PushController]); here only what is Second Brain's own —
 * its `device_id`, the «Invia prova» and a local-only «Disattiva».
 */
object PushManager : PushController({ ctx ->
    val app = ctx.container
    PushConfig(
        app = PushApp.BRAIN, label = "ERI Brain", prefsName = PREFS, logTag = TAG,
        profiles = app.profiles, http = app.http, scope = app.appScope,
        deviceId = { PushManager.deviceId(ctx) },
        serverErrorPrefix = "Server: ", missingTokenError = "Server: token assente",
    )
}) {
    const val NTFY_PACKAGE = "io.heckel.ntfy"

    /** A random UUID of this installation (not ANDROID_ID). */
    fun deviceId(ctx: Context): String {
        val p = ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        p.getString("device_id", null)?.let { return it }
        val id = "android-" + UUID.randomUUID().toString()
        p.edit { putString("device_id", id) }
        return id
    }

    /** «Disattiva»: closes every instance on the phone (the server drops dead endpoints at the next send). */
    override fun disable(ctx: Context) {
        val r = registrar(ctx)
        r.setEnabled(false)
        ctx.container.profiles.state.value.profiles.forEach { r.forgetLocal(it) }
        r.refresh()
    }

    /**
     * «Invia prova»: test notification for the active profile, from the real
     * server. A stale registration (revoked token) is renewed on the spot.
     */
    suspend fun sendTest(ctx: Context): String = try {
        val r = ctx.container.repository.api().testPush(deviceId(ctx), PushApp.BRAIN)
        Log.i(TAG, "push test: sent=${r.sent} failed=${r.failed} stale=${r.results.count { it.stale }}")
        if (r.sent == 0) resyncActive(ctx)
        PushSyncPolicy.testResultText(r.sent, r.results)
    } catch (e: io.github.enricof64.eri.shared.net.BrainApiException) {
        when (e.code) {
            "push.no_devices" -> { resyncActive(ctx); PushSyncPolicy.testResultText(0, emptyList()) }
            else -> "Prova non riuscita: ${e.message}"
        }
    }

    private suspend fun resyncActive(ctx: Context) {
        val active = ctx.container.profiles.state.value.active ?: return
        registrar(ctx).resync(active)
    }
}
