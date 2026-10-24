package io.github.enricof64.eri.push

import android.app.Activity
import android.content.Context
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.push.PushApp
import io.github.enricof64.eri.shared.push.PushRegistration
import io.github.enricof64.eri.shared.push.PushSyncPolicy
import io.github.enricof64.eri.shared.push.PushSyncReason
import io.github.enricof64.eri.shared.push.PushSyncRecord
import io.github.enricof64.eri.shared.push.PushUnregistration
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.security.MessageDigest
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.unifiedpush.android.connector.UnifiedPush
import java.util.UUID

/** Stato di un profilo rispetto alle notifiche. */
data class ProfilePush(val registered: Boolean = false, val error: String? = null)

data class PushState(
    /** L'utente le ha attivate (scelta esplicita, persistita). */
    val enabled: Boolean = false,
    /** Pacchetto del distributore in uso (es. io.heckel.ntfy), se c'è. */
    val distributor: String? = null,
    /** Almeno un distributore UnifiedPush è installato. */
    val distributorInstalled: Boolean = false,
    val profiles: Map<String, ProfilePush> = emptyMap(),
)

/**
 * Collante fra il connector UnifiedPush, il server e la UI.
 *
 * - Un'**istanza** UnifiedPush per profilo (`instance = profile.id`): ogni
 *   profilo ha il suo endpoint, registrato sul server col SUO token.
 * - `device_id`: un UUID casuale di questa installazione (non ANDROID_ID).
 * - Nessun polling: senza distributore la UI lo dice e basta (SPEC §4.A).
 */
object PushManager {
    private const val TAG = "BrainPush"
    private const val PREFS = "brain_push"
    const val NTFY_PACKAGE = "io.heckel.ntfy"

    private val _state = MutableStateFlow(PushState())
    val state: StateFlow<PushState> = _state.asStateFlow()

    private fun prefs(ctx: Context) = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun deviceId(ctx: Context): String {
        val p = prefs(ctx)
        p.getString("device_id", null)?.let { return it }
        val id = "android-" + UUID.randomUUID().toString()
        p.edit { putString("device_id", id) }
        return id
    }

    /** Rilegge lo stato da preferenze e connector (all'avvio e dopo ogni cambio). */
    fun refresh(ctx: Context) {
        val p = prefs(ctx)
        val profiles = ctx.container.profiles.state.value.profiles
        _state.value = PushState(
            enabled = p.getBoolean("enabled", false),
            distributor = runCatching { UnifiedPush.getAckDistributor(ctx) }.getOrNull(),
            distributorInstalled = runCatching { UnifiedPush.getDistributors(ctx).isNotEmpty() }.getOrDefault(false),
            profiles = profiles.associate { pr ->
                pr.id to ProfilePush(
                    // on the SERVER, with the current token (not just an endpoint from the distributor)
                    registered = p.getString("endpoint.${pr.id}", null) != null &&
                        p.getString("sync.fp.${pr.id}", null) != null,
                    error = p.getString("error.${pr.id}", null),
                )
            },
        )
    }

    /**
     * Attivazione esplicita dall'interfaccia: sceglie il distributore (quello
     * predefinito, o chiede ad Android se ce ne sono più d'uno) e registra
     * tutti i profili. `onResult(false)` = nessun distributore.
     */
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
        val profiles = ctx.container.profiles.state.value.profiles
        profiles.forEach { forget(ctx, it) }
        refresh(ctx)
    }

    /**
     * Da chiamare all'avvio e quando cambia l'elenco dei profili: il connector
     * raccomanda di ri-registrarsi a ogni avvio (il distributore risponde con lo
     * stesso endpoint, e il server fa un upsert).
     */
    fun registerAll(ctx: Context) {
        val p = prefs(ctx)
        if (!p.getBoolean("enabled", false)) { refresh(ctx); return }
        if (UnifiedPush.getAckDistributor(ctx) == null && UnifiedPush.getSavedDistributor(ctx) == null) {
            refresh(ctx); return
        }
        ctx.container.profiles.state.value.profiles.forEach { pr ->
            runCatching {
                UnifiedPush.register(ctx, instance = pr.id, messageForDistributor = "ERI Brain · ${pr.name}")
            }.onFailure { Log.w(TAG, "register ${pr.id}: ${it.message}") }
        }
        refresh(ctx)
        // The distributor only calls back when the endpoint CHANGES: a new
        // token (or a revoked old one) must reach the server from here.
        ctx.container.appScope.launch { syncAll(ctx, checkServer = true) }
    }

    private val syncLock = Mutex()

    /**
     * (Re-)registers on the server every profile whose last successful
     * registration is missing, was made with another token or endpoint, is
     * older than [PushSyncPolicy.MAX_AGE_MS], or that the server reports
     * unhealthy (`GET /status`, only with [checkServer]). Call it at app start,
     * on profile switch and after a token change.
     */
    suspend fun syncAll(ctx: Context, checkServer: Boolean = false) = syncLock.withLock {
        if (!prefs(ctx).getBoolean("enabled", false)) return@withLock
        ctx.container.profiles.state.value.profiles.forEach { pr ->
            runCatching { syncProfile(ctx, pr, checkServer, null) }
                .onFailure { Log.w(TAG, "push sync ${pr.name}: ${it.message}") }
        }
        refresh(ctx)
    }

    private suspend fun syncProfile(ctx: Context, profile: Profile, checkServer: Boolean, forced: PushSyncReason?) {
        val p = prefs(ctx)
        val instance = profile.id
        val endpoint = p.getString("endpoint.$instance", null) ?: return   // the distributor has not answered yet
        val token = ctx.container.profiles.token(instance) ?: return
        val api = BrainApi(profile.serverUrl, token, ctx.container.http)
        val fp = fingerprint(token)
        val last = p.getString("sync.fp.$instance", null)?.let { f ->
            PushSyncRecord(p.getString("sync.endpoint.$instance", "") ?: "", f, p.getLong("sync.at.$instance", 0L))
        }
        var healthy: Boolean? = null
        if (forced == null && checkServer && last != null && last.tokenFingerprint == fp) {
            healthy = runCatching { api.pushStatus(deviceId(ctx), PushApp.BRAIN) }
                .onSuccess { if (!it.healthy) Log.i(TAG, "server: push registration of ${profile.name} unhealthy (${it.reason})") }
                .getOrNull()?.healthy
        }
        val reason = forced ?: PushSyncPolicy.reason(last, endpoint, fp, System.currentTimeMillis(), healthy) ?: return
        val p256dh = p.getString("p256dh.$instance", null)
        val auth = p.getString("auth.$instance", null)
        val now = System.currentTimeMillis()
        when (PushSyncPolicy.keysAction(p256dh != null && auth != null,
            fromDistributor = reason == PushSyncReason.ENDPOINT_CHANGED,
            lastRekeyMs = p.getLong("rekey.at.$instance", 0L).takeIf { it > 0 }, nowMs = now)) {
            PushSyncPolicy.KeysAction.SEND_KEYS, PushSyncPolicy.KeysAction.REGISTER_PLAIN -> Unit
            PushSyncPolicy.KeysAction.WAIT -> { Log.i(TAG, "push ${profile.name}: waiting for a fresh endpoint"); return }
            PushSyncPolicy.KeysAction.FRESH_ENDPOINT -> {
                // Never register without keys (it would turn the push into
                // plaintext): a fresh UnifiedPush registration brings a new
                // endpoint AND keys, and onNewEndpoint registers it.
                Log.i(TAG, "push ${profile.name}: ${reason.log}, no Web Push keys stored -> fresh UnifiedPush registration")
                p.edit { putLong("rekey.at.$instance", now) }
                runCatching {
                    UnifiedPush.unregister(ctx, instance)
                    UnifiedPush.register(ctx, instance = instance, messageForDistributor = "ERI Brain · ${profile.name}")
                }.onFailure { Log.w(TAG, "fresh registration ${profile.name}: ${it.message}") }
                return
            }
        }
        Log.i(TAG, "push re-register ${profile.name}: ${reason.log}")
        val err = try {
            api.registerPush(PushRegistration(endpoint, deviceId(ctx), profile.name, instance, p256dh, auth, app = PushApp.BRAIN))
            null
        } catch (e: Exception) {
            Log.w(TAG, "registrazione sul server fallita per ${profile.name}: ${e.message}")
            e.message ?: e::class.simpleName
        }
        p.edit {
            if (err == null) {
                putString("sync.fp.$instance", fp); putString("sync.endpoint.$instance", endpoint)
                putLong("sync.at.$instance", System.currentTimeMillis()); remove("error.$instance")
            } else putString("error.$instance", "Server: $err")
        }
    }

    /** A short SHA-256 of the token: tells "same token" apart without storing it. */
    private fun fingerprint(token: String): String =
        MessageDigest.getInstance("SHA-256").digest(token.toByteArray())
            .take(12).joinToString("") { "%02x".format(it) }

    /** Chiamata dal servizio quando il distributore dà un endpoint nuovo. */
    suspend fun onNewEndpoint(ctx: Context, instance: String, url: String, p256dh: String?, auth: String?) {
        val app = ctx.container
        val profile = app.profiles.state.value.profiles.firstOrNull { it.id == instance }
        if (profile == null) {
            // Profilo cancellato nel frattempo: l'istanza non serve più.
            runCatching { UnifiedPush.unregister(ctx, instance) }
            return
        }
        // Endpoint and Web Push keys are kept: re-registering after a token
        // change needs them, and the distributor will not send them again.
        prefs(ctx).edit {
            putString("endpoint.$instance", url)
            if (p256dh != null && auth != null) { putString("p256dh.$instance", p256dh); putString("auth.$instance", auth) }
            else { remove("p256dh.$instance"); remove("auth.$instance") }
        }
        if (app.profiles.token(instance) == null) {
            prefs(ctx).edit { putString("error.$instance", "Server: token assente") }
        } else {
            syncLock.withLock { syncProfile(ctx, profile, checkServer = false, forced = PushSyncReason.ENDPOINT_CHANGED) }
        }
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

    /**
     * Profilo rimosso (o notifiche spente): prima si avvisa il server COL TOKEN
     * del profilo — dopo la rimozione il token non c'è più — poi si chiude
     * l'istanza UnifiedPush. Il server è "best effort": se non risponde,
     * l'endpoint morto verrà tolto al primo invio (ntfy risponde 404/410…
     * oppure resta un topic senza abbonati, innocuo).
     */
    suspend fun forgetProfile(ctx: Context, profile: Profile) {
        runCatching { api(ctx, profile)?.unregisterPush(PushUnregistration(deviceId(ctx), profile.id, app = PushApp.BRAIN)) }
            .onFailure { Log.i(TAG, "deregistrazione sul server non riuscita: ${it.message}") }
        forget(ctx, profile)
        refresh(ctx)
    }

    private fun forget(ctx: Context, profile: Profile) {
        runCatching { UnifiedPush.unregister(ctx, profile.id) }
        val i = profile.id
        prefs(ctx).edit {
            listOf("endpoint", "error", "p256dh", "auth", "sync.fp", "sync.endpoint", "sync.at", "rekey.at")
                .forEach { remove("$it.$i") }
        }
    }

    fun profileName(ctx: Context, instance: String): String? =
        ctx.container.profiles.state.value.profiles.firstOrNull { it.id == instance }?.name

    private suspend fun api(ctx: Context, profile: Profile): BrainApi? {
        val app = ctx.container
        val token = app.profiles.token(profile.id) ?: return null
        return BrainApi(profile.serverUrl, token, app.http)
    }

    /**
     * «Invia prova»: notifica di prova per il profilo attivo, dal server vero.
     * A stale registration (revoked token) is renewed on the spot.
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
        runCatching { syncLock.withLock { syncProfile(ctx, active, checkServer = false, forced = PushSyncReason.FORCED) } }
        refresh(ctx)
    }
}
