// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.calls

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.calls.CallerIndex
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileBinding
import java.io.File

/**
 * Pezzi comuni di P7: il profilo delle chiamate, il client, l'indice locale
 * numero → contatto (un file JSON per profilo in filesDir).
 */
object CallsCore {
    const val TAG = "BrainCalls"
    private const val INDEX_TTL_MS = 12 * 3_600_000L

    @Volatile private var cached: Pair<String, CallerIndex>? = null

    /**
     * Il profilo delle chiamate: SOLO quello legato in Impostazioni quando si è
     * accesa la scheda o l'import (audit multi-utente, punto 20). Mai l'attivo
     * per ripiego: con due profili sul telefono le registrazioni di uno non
     * devono finire nell'account dell'altro perché si è cambiato profilo.
     * Installazioni di prima, senza legame salvato: vale l'unico profilo del
     * telefono (e il legame si salva); con più profili niente, finché non lo si
     * riaccende da Profili → Chiamate.
     */
    fun profile(context: Context): Profile? {
        val st = context.container.profiles.state.value
        val s = CallSettings.get(context)
        s.profileId?.let { return ProfileBinding.exact(st, it) }
        val sole = ProfileBinding.legacyOwner(st) ?: return null
        if (s.cardEnabled || s.importEnabled) s.profileId = sole.id
        return sole
    }

    suspend fun api(context: Context): SectionsApi? = profile(context)?.let { apiFor(context, it) }

    /** Il client di [p], col suo token. */
    suspend fun apiFor(context: Context, p: Profile): SectionsApi? {
        val token = context.container.profiles.token(p.id) ?: return null
        return SectionsApi(p.serverUrl, token, context.container.http)
    }

    /** Il client di esattamente [profileId] (es. «Annulla» su una notifica di quel profilo); null se non c'è più. */
    suspend fun apiFor(context: Context, profileId: String): SectionsApi? =
        ProfileBinding.exact(context.container.profiles.state.value, profileId)?.let { apiFor(context, it) }

    /**
     * Il profilo è stato tolto dal telefono: via il suo indice dei numeri e, se
     * era quello delle chiamate, scheda e import si spengono (si riaccendono
     * scegliendo di nuovo il profilo).
     */
    fun forgetProfile(context: Context, profileId: String) {
        indexFile(context, profileId).delete()
        if (cached?.first == profileId) cached = null
        val s = CallSettings.get(context)
        if (s.profileId == profileId) {
            s.cardEnabled = false
            s.importEnabled = false
            s.profileId = null
            s.indexSyncedAt = 0L
            s.indexSize = 0
            s.indexError = null
        }
    }

    private fun indexFile(context: Context, profileId: String) =
        File(context.filesDir, "calls/caller-index-${profileId.filter { it.isLetterOrDigit() || it == '-' }}.json")

    /** Indice del profilo delle chiamate (vuoto se mai sincronizzato). Lettura dal disco una volta sola. */
    fun index(context: Context): CallerIndex = profile(context)?.let { index(context, it.id) } ?: CallerIndex()

    /** Indice di [profileId] (quello catturato all'inizio di un lavoro). */
    fun index(context: Context, profileId: String): CallerIndex {
        cached?.takeIf { it.first == profileId }?.let { return it.second }
        val f = indexFile(context, profileId)
        val idx = if (f.isFile) CallerIndex.fromJson(runCatching { f.readText() }.getOrNull()) else CallerIndex()
        cached = profileId to idx
        return idx
    }

    fun indexStale(context: Context): Boolean =
        System.currentTimeMillis() - CallSettings.get(context).indexSyncedAt > INDEX_TTL_MS

    /**
     * Scarica l'indice dal server. Se il server non è pronto (503
     * `caller.index_unavailable`) o non risponde, si tiene quello vecchio.
     * Ritorna il numero di voci, o null se non aggiornato.
     */
    suspend fun syncIndex(context: Context): Int? {
        val s = CallSettings.get(context)
        val p = profile(context) ?: return null
        val api = apiFor(context, p) ?: return null
        return try {
            val idx = CallerIndex.from(api.callerIndex())
            val f = indexFile(context, p.id)
            f.parentFile?.mkdirs()
            val tmp = File(f.path + ".tmp")
            // Removed or re-bound while downloading: nothing is written for it.
            if (profile(context)?.id != p.id) return null
            tmp.writeText(idx.toJson())
            tmp.renameTo(f)
            cached = p.id to idx
            s.indexSyncedAt = System.currentTimeMillis()
            s.indexSize = idx.size
            s.indexError = null
            Log.i(TAG, "indice chiamante sincronizzato: ${idx.size} numeri")
            idx.size
        } catch (e: BrainApiException) {
            s.indexError = if (e.code == "caller.index_unavailable") "Il server non ha ancora l'indice dei numeri" else e.message
            Log.w(TAG, "indice non aggiornato: ${e.code} ${e.message}")
            null
        }
    }

    /** Dopo «Crea contatto»: il numero entra subito nell'indice locale, senza aspettare la sincronizzazione. */
    fun forget() { cached = null }
}
