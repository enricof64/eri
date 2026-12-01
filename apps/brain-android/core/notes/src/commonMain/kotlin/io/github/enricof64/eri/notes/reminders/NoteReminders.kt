// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.reminders

import io.github.enricof64.eri.notes.resources.Res
import io.github.enricof64.eri.notes.resources.remind_notif_title
import io.github.enricof64.eri.notes.sync.NotesRemote
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.atStartOfDayIn
import kotlinx.datetime.atTime
import kotlinx.datetime.plus
import kotlinx.datetime.toInstant
import kotlinx.datetime.toLocalDateTime
import kotlinx.datetime.Instant
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull
import org.jetbrains.compose.resources.getString

/** A reminder the server holds (`/v1/note-reminders`, SPEC §188.2); [at] in epoch seconds. */
data class ServerReminder(val id: String, val noteId: Long, val title: String, val at: Long)

/**
 * A notification scheduled on THIS phone for a note. [id] is the server's reminder id, or `l-…` for one that exists only here
 * (set offline, or for a note not on the server yet). [noteKey] says which note a tap opens: `r:<remote id>` or `l:<local id>`.
 */
data class PendingReminder(val id: String, val noteKey: String, val at: Long)

/** What only the platform can do: local notifications (iOS `UNUserNotificationCenter`). */
interface ReminderScheduler {
    /** False when the platform cannot notify (the dialog is not offered). */
    val available: Boolean get() = false

    /** Asks the person once if needed; true = alerts are allowed now. */
    suspend fun requestPermission(): Boolean = false

    /** The notifications waiting to fire. */
    suspend fun pending(): List<PendingReminder> = emptyList()

    fun schedule(r: PendingReminder, title: String, body: String) {}
    fun cancel(id: String) {}
}

/** What the plan says to do with the phone's notifications after reading the server's list. */
data class ReminderSyncPlan(val schedule: List<ServerReminder>, val cancel: List<String>)

/** «Remind me»: the quick choices, the server's list, and the reconciliation with the phone. Pure, unit-tested. */
object ReminderPlan {
    enum class Preset { IN_AN_HOUR, THIS_EVENING, TOMORROW_MORNING }

    /** iOS keeps at most 64 pending local notifications; leave room. */
    const val MAX_LOCAL = 60

    /** The quick choices from [nowSeconds] in [zone]: «this evening» only while there is more than 30 minutes before 18:00. */
    fun presets(nowSeconds: Long, zone: TimeZone): List<Pair<Preset, Long>> = buildList {
        val now = Instant.fromEpochSeconds(nowSeconds)
        val today = now.toLocalDateTime(zone).date
        add(Preset.IN_AN_HOUR to (nowSeconds + 3_600) / 60 * 60)
        val evening = today.atTime(18, 0).toInstant(zone).epochSeconds
        if (nowSeconds < evening - 30 * 60) add(Preset.THIS_EVENING to evening)
        add(Preset.TOMORROW_MORNING to today.plus(1, DateTimeUnit.DAY).atTime(9, 0).toInstant(zone).epochSeconds)
    }

    /** The epoch seconds of a local date and time. */
    fun at(zone: TimeZone, year: Int, month: Int, day: Int, hour: Int, minute: Int): Long =
        LocalDateTime(year, month, day, hour, minute).toInstant(zone).epochSeconds

    fun parse(d: JsonObject): List<ServerReminder> = ((d["reminders"] as? JsonArray) ?: JsonArray(emptyList()))
        .mapNotNull { it as? JsonObject }
        .mapNotNull { o ->
            val id = (o["id"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return@mapNotNull null
            val at = (o["at"] as? JsonPrimitive)?.longOrNull ?: return@mapNotNull null
            val note = (o["note_id"] as? JsonPrimitive)?.longOrNull ?: return@mapNotNull null
            val title = (o["title"] as? JsonPrimitive)?.takeIf { it.isString }?.content.orEmpty()
            ServerReminder(id, note, title, at)
        }.sortedBy { it.at }

    /**
     * The server's list is the truth for the reminders it holds: one that vanished there (done, deleted on the web or Android) is cancelled
     * here, one that is new and in the future is scheduled, nearest first, never beyond [MAX_LOCAL]. A `l-…` reminder never reached the
     * server and is left alone.
     */
    fun reconcile(server: List<ServerReminder>, pending: List<PendingReminder>, nowSeconds: Long): ReminderSyncPlan {
        val serverIds = server.map { it.id }.toSet()
        val cancel = pending.filter { !it.id.startsWith(LOCAL_PREFIX) && it.id !in serverIds }.map { it.id }
        val keep = pending.filter { it.id !in cancel }
        val have = keep.map { it.id }.toSet()
        val room = (MAX_LOCAL - keep.size).coerceAtLeast(0)
        val add = server.filter { it.id !in have && it.at > nowSeconds + 5 }.sortedBy { it.at }.take(room)
        return ReminderSyncPlan(add, cancel)
    }

    const val LOCAL_PREFIX = "l-"
}

/** The result of setting a reminder. */
sealed interface ReminderAdded {
    /** [onServer]: Android and the web see it too; [alertsAllowed]: false = the person refused notifications on this phone. */
    data class Ok(val id: String, val onServer: Boolean, val alertsAllowed: Boolean, val serverError: String?) : ReminderAdded
}

/** The result of cancelling one. */
sealed interface ReminderRemoved {
    data object Ok : ReminderRemoved
    /** A reminder the server holds cannot be cancelled without the server (it would come back at the next sync). */
    data object NeedsServer : ReminderRemoved
    data class Failed(val error: String) : ReminderRemoved
}

/**
 * ERI Note's reminders on a phone that has no push (iOS on the free Apple account): the reminder is a **local notification** on this phone and,
 * when the note is on the server and the phone is online, also a server record (so Android and the web list it, SPEC §188.2). When the app
 * opens, [reconcile] makes the phone's notifications match the server's list. A reminder set offline stays on this phone only.
 */
class NoteReminders(
    private val scheduler: ReminderScheduler,
    private val remote: NotesRemote?,
    private val clock: () -> Long,
    private val newId: () -> String,
    /** The notification's title («Reminder»): localized, so asked when needed. */
    private val notificationTitle: suspend () -> String = { getString(Res.string.remind_notif_title) },
) {
    val available: Boolean get() = scheduler.available

    /** The reminders waiting on this phone for a note (its local id and, when it has one, its server id). */
    suspend fun listFor(localId: String, remoteId: Long?): List<PendingReminder> {
        val keys = setOfNotNull("l:$localId", remoteId?.let { "r:$it" })
        return scheduler.pending().filter { it.noteKey in keys }.sortedBy { it.at }
    }

    suspend fun add(localId: String, remoteId: Long?, noteTitle: String, at: Long, online: Boolean): ReminderAdded.Ok {
        val allowed = scheduler.requestPermission()
        var id = LOCAL_ID + newId()
        var onServer = false
        var serverError: String? = null
        if (remote != null && remoteId != null && online) {
            try {
                id = remote.addNoteReminder(remoteId, noteTitle, at).id
                onServer = true
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                serverError = e.message ?: e::class.simpleName
            }
        }
        val key = if (remoteId != null) "r:$remoteId" else "l:$localId"
        scheduler.schedule(PendingReminder(id, key, at), title = notificationTitle(), body = noteTitle.ifBlank { "…" })
        return ReminderAdded.Ok(id, onServer, allowed, serverError)
    }

    suspend fun remove(id: String, online: Boolean): ReminderRemoved {
        if (!id.startsWith(ReminderPlan.LOCAL_PREFIX)) {
            val api = remote
            if (api == null || !online) return ReminderRemoved.NeedsServer
            try {
                api.deleteNoteReminder(id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                // already gone on the server (it fired, or was cancelled elsewhere): only the local one is left to cancel
                if (e.status != 404) return ReminderRemoved.Failed(e.message ?: "error")
            } catch (e: Exception) {
                return ReminderRemoved.Failed(e.message ?: e::class.simpleName.orEmpty())
            }
        }
        scheduler.cancel(id)
        return ReminderRemoved.Ok
    }

    /** Makes the phone's notifications match the server's list; quiet when offline or when there is no server. */
    suspend fun reconcile() {
        val api = remote ?: return
        if (!scheduler.available) return
        val server = try {
            api.noteReminders(null)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return
        }
        val plan = ReminderPlan.reconcile(server, scheduler.pending(), clock())
        plan.cancel.forEach(scheduler::cancel)
        val title = notificationTitle()
        plan.schedule.forEach { scheduler.schedule(PendingReminder(it.id, "r:${it.noteId}", it.at), title, it.title.ifBlank { "…" }) }
    }

    private companion object {
        const val LOCAL_ID = ReminderPlan.LOCAL_PREFIX
    }
}
