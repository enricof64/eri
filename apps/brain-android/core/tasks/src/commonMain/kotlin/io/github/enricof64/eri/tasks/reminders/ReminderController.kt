// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.reminders

import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.domain.TaskOps
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.datetime.TimeZone

/** Whether the person let the app notify. [UNKNOWN] = not asked yet. */
enum class ReminderPermission { UNKNOWN, ALLOWED, DENIED }

/** What a tap on a reminder (or one of its buttons) asks for. */
enum class ReminderAction { OPEN, DONE, SNOOZE }

class ReminderEvent(val action: ReminderAction, val localId: String)

/** The phone's notification centre, as the controller needs it (iOS: `UNUserNotificationCenter`). */
interface ReminderPlatform {
    suspend fun permission(): ReminderPermission

    /** Shows the system prompt (once; afterwards the system answers without asking). */
    suspend fun requestPermission(): ReminderPermission

    /** Makes the pending `rem:` notifications exactly [alarms] (nothing else is touched). */
    suspend fun replaceAll(alarms: List<ReminderAlarm>)

    /** One extra notification ([ReminderAlarm.snoozeId]); not touched by [replaceAll]. */
    suspend fun scheduleOne(alarm: ReminderAlarm, id: String)

    /** Removes the pending and the delivered notifications of a task (it was done or snoozed). */
    suspend fun cancel(localId: String)

    suspend fun pendingCount(): Int
    fun openSystemSettings()
}

/** What the reminders card shows. */
data class ReminderState(val permission: ReminderPermission = ReminderPermission.UNKNOWN, val scheduled: Int = 0)

/**
 * Keeps the phone's notifications equal to the reminders of the tasks (SPEC §401): the plan is recomputed from the store on
 * every change (debounced), after each sync and when the app comes back to the front, and handed to [platform]. The first
 * time there is something to ring and the system has not been asked, it asks.
 */
class ReminderController(
    private val store: TaskStore,
    private val platform: ReminderPlatform,
    private val scope: CoroutineScope,
    private val clock: () -> Long,
    private val zone: () -> TimeZone = { TimeZone.currentSystemDefault() },
    private val ops: TaskOps? = null,
) {
    private val _state = MutableStateFlow(ReminderState())
    val state: StateFlow<ReminderState> = _state.asStateFlow()
    private val lock = Mutex()
    private var asked = false
    private val _opened = Channel<String>(Channel.BUFFERED)

    /** A tap on a reminder: the task to show (one consumer; a tap that launched the app waits here). */
    val opened: Flow<String> = _opened.receiveAsFlow()

    /** Follows the store, and [events] (the notification taps and buttons). */
    @OptIn(FlowPreview::class)
    fun start(events: Flow<ReminderEvent>? = null) {
        scope.launch { store.changes.debounce(1_000).collect { runCatching { refresh() } } }
        if (events != null) scope.launch { events.collect { runCatching { handle(it) } } }
    }

    suspend fun refresh() = lock.withLock {
        val alarms = ReminderSchedule.alarms(store.all(), clock(), zone())
        var p = platform.permission()
        if (p == ReminderPermission.UNKNOWN && alarms.isNotEmpty() && !asked) {
            asked = true
            p = platform.requestPermission()
        }
        platform.replaceAll(if (p == ReminderPermission.ALLOWED) alarms else emptyList())
        _state.value = ReminderState(p, platform.pendingCount())
    }

    /** The card's «Allow» button. */
    suspend fun allow() {
        asked = true
        platform.requestPermission()
        refresh()
    }

    fun openSystemSettings() = platform.openSystemSettings()

    suspend fun handle(e: ReminderEvent) {
        when (e.action) {
            ReminderAction.OPEN -> _opened.trySend(e.localId)
            ReminderAction.DONE -> {
                ops?.setDone(e.localId, true)
                platform.cancel(e.localId)
            }
            ReminderAction.SNOOZE -> {
                platform.cancel(e.localId)
                val t = store.get(e.localId)?.takeIf { !it.deleted && !it.fields.done } ?: return
                val at = clock() + SNOOZE_MS
                platform.scheduleOne(ReminderAlarm(t.localId, 0, at, t.fields.title, ReminderSchedule.body(t, zone())), ReminderAlarm.snoozeId(t.localId))
            }
        }
        _state.update { it.copy(scheduled = platform.pendingCount()) }
    }

    companion object {
        const val SNOOZE_MS = 3_600_000L
    }
}
