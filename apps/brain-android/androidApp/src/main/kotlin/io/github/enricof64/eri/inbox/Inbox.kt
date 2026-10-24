package io.github.enricof64.eri.inbox

import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.ui.sections.sections
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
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

    private val _unread = MutableStateFlow(0)
    val unread: StateFlow<Int> = _unread.asStateFlow()

    private val _changes = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
    /** Emesso quando arriva una notifica nuova: la sezione aperta ricarica. */
    val changes: SharedFlow<Unit> = _changes.asSharedFlow()

    fun setUnread(n: Int) { _unread.value = n.coerceAtLeast(0) }

    /** Rilegge il contatore dal server; senza rete resta quello di prima. */
    suspend fun refresh(app: AppContainer) {
        try {
            if (app.profiles.state.value.active == null) { _unread.value = 0; return }
            _unread.value = app.sections.api().notificationsUnread()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.i(TAG, "contatore non letto non aggiornato: ${e.message}")
        }
    }

    fun refreshAsync(app: AppContainer) { app.appScope.launch { refresh(app) } }

    /** Un messaggio UnifiedPush è arrivato: contatore e sezione aperta si aggiornano. */
    fun onPush(app: AppContainer) {
        _changes.tryEmit(Unit)
        refreshAsync(app)
    }

    /** Tocco su una notifica del cassetto che porta l'id dell'archivio. */
    fun markReadFromNotification(app: AppContainer, id: String) {
        app.appScope.launch {
            try {
                setUnread(app.sections.api().markNotificationRead(id).unread)
                _changes.tryEmit(Unit)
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
