// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.local

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.push.Notifier
import io.github.enricof64.eri.shared.assist.AssistTextSession
import io.github.enricof64.eri.shared.push.PushMessage
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Svuota la coda offline (SPEC §4.B) quando la rete torna: ogni richiesta va
 * al server col SUO profilo (quello attivo quando è stata fatta), mai con
 * quello attivo adesso: con due profili sul telefono il token di uno non deve
 * mai portare la domanda dell'altro (audit multi-utente, punto 20/26). Le
 * richieste vecchie senza profilo partono solo se il telefono ha un profilo
 * solo; altrimenti si scartano. La risposta arriva come notifica che apre la
 * chat ERI, col nome del profilo.
 *
 * Gira finché vive il processo dell'app; se Android lo ha chiuso, la coda
 * resta sul telefono e parte alla prossima apertura con la rete.
 */
object OfflineQueueRunner {
    private const val TAG = "BrainLocal"
    private val lock = Mutex()

    fun start(context: Context, app: AppContainer) {
        val appContext = context.applicationContext
        app.appScope.launch {
            app.connectivity.onlineFlow.filter { it }.collect { drain(appContext, app) }
        }
    }

    suspend fun drain(context: Context, app: AppContainer) = lock.withLock {
        if (app.offlineQueue.all().isEmpty()) return@withLock
        // One snapshot of the profiles for the whole drain: a switch in the middle changes nothing.
        val state = app.profiles.state.value
        val sent = runCatching {
            app.offlineQueue.drainBound(
                state,
                send = { item, owner ->
                    val turn = try {
                        AssistTextSession(app.repository.apiFor(owner.id)).send(item.text)
                    } catch (e: Exception) {
                        app.connectivity.markServerFailure()
                        throw e
                    }
                    app.connectivity.markServerOk()
                    turn.text
                },
                notify = { item, owner, answer ->
                    Notifier.show(
                        context,
                        PushMessage(type = "assist", title = "«${item.text.take(60)}»", body = answer.ifBlank { "(risposta vuota)" }, deepLink = "brain://eri"),
                        owner.name,
                        owner.id,
                    )
                },
            )
        }.onFailure { Log.w(TAG, "coda offline: ${it.message}") }.getOrNull()
        if (sent != null && sent > 0) Log.i(TAG, "coda offline: $sent richieste servite dal server")
    }
}
