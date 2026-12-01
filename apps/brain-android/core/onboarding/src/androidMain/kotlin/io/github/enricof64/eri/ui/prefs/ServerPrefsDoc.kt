// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.prefs

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.prefs.PrefsPatch
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonObject

/** What a settings card shows: the server's answer (or the offline copy) and how fresh it is. */
data class DocState(
    val view: JsonObject? = null,
    /** The last refresh failed on the network: [view] is the offline copy. */
    val offline: Boolean = false,
    /** Edits waiting to be pushed (made offline). */
    val pending: Boolean = false,
    val error: String? = null,
    val loading: Boolean = false,
)

/**
 * One server settings document of ONE profile (SPEC brain-assist §188.1), with the
 * rules of §182: the server has the person's choice; the phone keeps the last answer
 * (offline copy, per profile) and the edits not yet accepted (one merged patch, kept
 * across restarts). An edit is shown at once, pushed when possible; a refusal (4xx)
 * drops it and reloads (the server's value wins), a network error keeps it for later.
 */
class ServerPrefsDoc(
    context: Context,
    profileId: String,
    name: String,
    private val load: suspend () -> JsonObject,
    private val save: suspend (JsonObject) -> JsonObject,
) {
    private val prefs = context.applicationContext.getSharedPreferences("server_prefs", Context.MODE_PRIVATE)
    private val keyView = "$profileId:$name"
    private val keyPending = "$profileId:$name:pending"
    private val lock = Mutex()
    private val _state = MutableStateFlow(DocState(view = read(keyView), pending = read(keyPending) != null))
    val state: StateFlow<DocState> = _state.asStateFlow()

    private fun read(key: String): JsonObject? =
        prefs.getString(key, null)?.let { runCatching { BrainJson.parseToJsonElement(it) as? JsonObject }.getOrNull() }

    private fun write(key: String, v: JsonObject?) = prefs.edit { if (v == null) remove(key) else putString(key, v.toString()) }

    /** Push what waits, then GET. */
    suspend fun refresh() = lock.withLock {
        _state.update { it.copy(loading = true) }
        try {
            read(keyPending)?.let { pushLocked(it) }
            val v = load()
            write(keyView, v)
            _state.value = DocState(view = v, pending = read(keyPending) != null)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(loading = false, offline = e.isNetwork(), error = if (e.isNetwork()) null else e.short()) }
        }
    }

    /** The person changed something here. */
    suspend fun change(patch: JsonObject) = lock.withLock {
        val shown = _state.value.view?.let { PrefsPatch.apply(it, patch) }
        val pending = PrefsPatch.merge(read(keyPending), patch)
        write(keyPending, pending)
        shown?.let { write(keyView, it) }
        _state.update { it.copy(view = shown ?: it.view, pending = true, error = null) }
        try {
            pushLocked(pending)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(offline = e.isNetwork(), error = if (e.isNetwork()) null else e.short()) }
        }
    }

    private suspend fun pushLocked(pending: JsonObject) {
        try {
            val v = save(pending)
            write(keyPending, null)
            write(keyView, v)
            _state.value = DocState(view = v)
        } catch (e: BrainApiException) {
            if (e.status in 400..499) {
                // refused: the server's value wins, a bad value must not retry forever
                write(keyPending, null)
                runCatching { load() }.onSuccess { v -> write(keyView, v); _state.update { it.copy(view = v) } }
                _state.update { it.copy(pending = false) }
            }
            throw e
        }
    }
}

internal fun Throwable.isNetwork(): Boolean = (this as? BrainApiException)?.status == 0

internal fun Throwable.short(): String = (this as? BrainApiException)?.message?.take(160) ?: (message ?: this::class.simpleName ?: "error").take(160)
