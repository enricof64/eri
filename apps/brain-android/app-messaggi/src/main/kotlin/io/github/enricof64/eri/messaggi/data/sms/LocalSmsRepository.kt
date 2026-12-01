// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** The person's switch, plus the permission as the system currently reports it. */
data class LocalSmsState(
    /** «Read SMS from this phone»: OFF until the person turns it on. */
    val enabled: Boolean = false,
    /** `READ_SMS` as of the last [LocalSmsRepository.reevaluate] (it can be revoked at any time). */
    val permissionGranted: Boolean = false,
    /** At least one read of the provider completed since the source became active. */
    val loaded: Boolean = false,
    val messages: List<LocalSmsMessage> = emptyList(),
) {
    /** Reading the provider right now: switch on AND permission held. */
    val active: Boolean get() = enabled && permissionGranted
}

/** Persistence of the switch (a plain flag: no SMS content). */
interface LocalSmsSettings {
    var enabled: Boolean
}

/**
 * The in-memory mirror of this phone's SMS, kept fresh by a `ContentObserver` (debounced: Google
 * Messages writes a row and then flips `read`/`seen`, so one incoming SMS fires several changes)
 * plus [reevaluate] on app start/foreground.
 *
 * PRIVACY: [state] is the only place the messages live. They are never persisted by this app,
 * never uploaded and never logged; switching the feature off or losing the permission drops them
 * from memory at once.
 *
 * Only a bounded window is read ([SMS_WINDOW] SMS + [MMS_WINDOW] MMS, newest first). A conversation
 * the person opens calls [loadThread] to bring its full history in; those threads are re-read on
 * every pass too.
 */
class LocalSmsRepository(
    private val scope: CoroutineScope,
    private val ioDispatcher: CoroutineDispatcher,
    private val reader: SmsProviderReader,
    private val changes: ProviderChangeSource,
    private val settings: LocalSmsSettings,
    private val hasPermission: () -> Boolean,
    private val debounceMillis: Long = DEBOUNCE_MILLIS,
) {
    private val _state = MutableStateFlow(LocalSmsState(enabled = settings.enabled))
    val state: StateFlow<LocalSmsState> = _state.asStateFlow()

    private var stopObserving: (() -> Unit)? = null
    private var worker: Job? = null
    /** `true` = read now, `false` = read after the debounce. */
    private val requests = Channel<Boolean>(Channel.CONFLATED)
    private val lock = Any()
    private val extraThreads = LinkedHashSet<Long>()
    private val extra = HashMap<Long, List<LocalSmsMessage>>()

    /** Called at app start, on every foreground and after the permission prompt resolved: syncs
     * the state with the switch and the system permission, starts/stops the observer, and does a
     * catch-up read (the cheap "app start/foreground" refresh). */
    fun reevaluate() {
        val enabled = settings.enabled
        val granted = hasPermission()
        _state.update { it.copy(enabled = enabled, permissionGranted = granted) }
        if (enabled && granted) {
            startIfNeeded()
            requests.trySend(true)
        } else {
            stop()
        }
    }

    fun setEnabled(value: Boolean) {
        settings.enabled = value
        reevaluate()
    }

    /** Brings a whole provider thread into [state] (the person opened it). A no-op when inactive. */
    fun loadThread(threadId: Long) {
        if (!_state.value.active || !synchronized(lock) { extraThreads.add(threadId) }) return
        requests.trySend(true)
    }

    private fun startIfNeeded() {
        if (stopObserving == null) {
            stopObserving = changes.register { requests.trySend(false) }
        }
        if (worker?.isActive != true) {
            worker = scope.launch {
                for (immediate in requests) {
                    if (!immediate) delay(debounceMillis)
                    // Several changes during the debounce coalesce into this one read.
                    requests.tryReceive()
                    readNow()
                }
            }
        }
    }

    /** App left the foreground: stop observing (nothing to refresh while nobody looks; the next
     * [reevaluate] does the catch-up). The messages stay in memory for the process lifetime. */
    fun pause() {
        stopObserving?.invoke()
        stopObserving = null
        worker?.cancel()
        worker = null
    }

    private fun stop() {
        stopObserving?.invoke()
        stopObserving = null
        worker?.cancel()
        worker = null
        synchronized(lock) { extraThreads.clear(); extra.clear() }
        _state.update { it.copy(loaded = false, messages = emptyList()) }
    }

    private suspend fun readNow() {
        val recent = withContext(ioDispatcher) {
            if (!hasPermission()) return@withContext null
            val window = reader.readRecent(SMS_WINDOW, MMS_WINDOW)
            val threads = synchronized(lock) { extraThreads.toList() }
            for (t in threads) { val rows = reader.readThread(t); synchronized(lock) { extra[t] = rows } }
            window
        }
        if (recent == null) {
            reevaluate() // permission was revoked meanwhile: fall back gracefully
            return
        }
        val merged = LinkedHashMap<String, LocalSmsMessage>()
        for (m in recent) merged[m.id] = m
        for (list in synchronized(lock) { extra.values.toList() }) for (m in list) merged[m.id] = m
        // Only publish when something actually changed: the list is the input of the unified
        // conversation list, an identical re-emit would recompute it for nothing.
        val sorted = merged.values.sortedBy { it.timestampMillis }
        _state.update { if (it.loaded && it.messages == sorted) it else it.copy(loaded = true, messages = sorted) }
    }

    companion object {
        const val SMS_WINDOW = 3000
        const val MMS_WINDOW = 300
        const val DEBOUNCE_MILLIS = 1500L
    }
}
