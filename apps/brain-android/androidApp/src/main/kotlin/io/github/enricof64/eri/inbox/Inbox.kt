// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.inbox

import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.brainshell.sections.InboxState
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

/**
 * Stato dell'archivio delle notifiche condiviso da tutta l'app: il numero di
 * non lette (badge sulla barra, sul rail e sulla tessera «Notifiche») e il
 * segnale «è arrivato qualcosa» che fa ricaricare la sezione se è aperta.
 *
 * Chi lo aggiorna: l'avvio/ritorno in primo piano dell'app, il cambio di
 * profilo, ogni messaggio UnifiedPush, e la sezione stessa dopo un'azione.
 */
object Inbox {
    private const val TAG = "BrainInbox"

    /** Il contatore e il segnale vivono in `:core:brainshell` (li usa anche la sezione Notifiche, SPEC 603). */
    val state = InboxState()

    val unread: StateFlow<Int> get() = state.unread

    /** Emesso quando arriva una notifica nuova: la sezione aperta ricarica. */
    val changes: SharedFlow<Unit> get() = state.changes

    fun setUnread(n: Int) = state.setUnread(n)

    /**
     * Letta (o cancellata) nell'app = fuori dal cassetto: il badge dell'icona nel launcher conta le notifiche ancora lì, non le
     * non lette dell'app. Si ascolta dall'Application; la notifica che porta l'id nell'archivio è cercata negli extras.
     */
    fun watchResolved(context: Context, app: BrainServices) {
        val ctx = context.applicationContext
        appContext = ctx
        app.appScope.launch {
            state.resolved.collect { r -> io.github.enricof64.eri.push.Notifier.clearArchive(ctx, r.ids, r.at) }
        }
    }

    @Volatile private var appContext: Context? = null

    /** Rilegge il contatore dal server; senza rete resta quello di prima. Le notifiche del cassetto non più non lette se ne vanno. */
    suspend fun refresh(app: BrainServices) {
        try {
            if (app.profiles.state.value.active == null) { setUnread(0); return }
            val at = System.currentTimeMillis()
            // the unread list, not just the number: the drawer must match it row by row
            val page = app.sections.api().notifications(unread = true, category = null, before = null)
            setUnread(page.unread)
            // with several profiles the drawer also holds the other ones' notifications: the list of one cannot judge them
            if (app.profiles.state.value.profiles.size <= 1) appContext?.let { c ->
                io.github.enricof64.eri.push.Notifier.clearAgainstUnread(
                    c, page.results.map { it.id }.toSet(), complete = page.nextBefore == null && page.unread <= page.results.size, cutoff = at,
                )
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.i(TAG, "contatore non letto non aggiornato: ${e.message}")
        }
    }

    fun refreshAsync(app: BrainServices) { app.appScope.launch { refresh(app) } }

    /** Un messaggio UnifiedPush è arrivato: contatore e sezione aperta si aggiornano. */
    fun onPush(app: BrainServices) {
        state.changed()
        refreshAsync(app)
    }

    /** Tocco su una notifica del cassetto che porta l'id dell'archivio. */
    fun markReadFromNotification(app: BrainServices, id: String) {
        app.appScope.launch {
            try {
                val at = System.currentTimeMillis()
                setUnread(app.sections.api().markNotificationRead(id).unread)
                // the tap cancels its own notification; the buttons («Apri», «Annulla») do not, and neither do the siblings of the same row
                state.resolved(setOf(id), at)
                state.changed()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // Profilo diverso da quello della notifica (404) o niente rete: non è grave.
                Log.i(TAG, "notifica $id non segnata come letta: ${e.message}")
            }
        }
    }

    const val EXTRA_NOTIFICATION_ID = "io.github.enricof64.eri.notification_id"
}

/** Preferenze a parte per la cache dell'archivio (non in quelle dei profili). */
class InboxPrefsStorage(context: Context) : KeyValueStorage {
    private val prefs: SharedPreferences = context.getSharedPreferences("brain_inbox", Context.MODE_PRIVATE)
    override fun getString(key: String): String? = prefs.getString(key, null)
    override fun putString(key: String, value: String?) {
        prefs.edit { if (value == null) remove(key) else putString(key, value) }
    }
}
